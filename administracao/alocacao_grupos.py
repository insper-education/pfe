"""Otimização das pré-alocações do Capstone por programação inteira."""

from collections import Counter, defaultdict
from itertools import groupby
from math import isfinite
from operator import itemgetter
from typing import Dict, NamedTuple

from projetos.models import AreaDeInteresse
from users.models import Opcao


# Pontua as opções registradas de 1 a 5, inclusive quando a lista é parcial.
# O valor decrescente permite deixar vagas em aberto quando preenchê-las
# degradaria as preferências da turma.
PONTOS_PRIORIDADE = (100, 84, 70, 58, 48)
PONTOS_CURSO = 18
PONTOS_AREA = {1: 3, 2: 2, 3: 1}
PONTOS_GRUPO_DE_QUATRO = 12
ESCALA_PONTOS = 2000  # preserva centésimos de CR em uma função objetivo inteira


class ErroOtimizacao(RuntimeError):
    """O solver não produziu uma resposta utilizável."""


class ResultadoAlocacao(NamedTuple):
    alocacoes: Dict[int, int]
    otimo: bool


def _carregar_preferencias(alunos, propostas):
    alunos_por_id = {aluno.pk: aluno for aluno in alunos}
    propostas_por_id = {proposta.pk: proposta for proposta in propostas}
    escolhas = (
        Opcao.objects.filter(
            aluno_id__in=alunos_por_id,
            proposta_id__in=propostas_por_id,
            prioridade__range=(1, len(PONTOS_PRIORIDADE)),
        )
        .order_by("proposta_id", "aluno_id", "prioridade")
        .values_list("proposta_id", "aluno_id", "prioridade")
    )
    # Em caso de registros repetidos, usa a melhor prioridade válida do par.
    prioridades = {par: next(opcoes)[2] for par, opcoes in groupby(escolhas, key=itemgetter(0, 1))}
    candidatos = Counter(proposta_id for proposta_id, _ in prioridades)
    prioridades = {
        (proposta_id, aluno_id): prioridade
        for (proposta_id, aluno_id), prioridade in prioridades.items()
        if candidatos[proposta_id] >= 3
    }
    if not prioridades:
        return {}, {}

    areas_alunos = defaultdict(dict)
    areas = AreaDeInteresse.objects.filter(
        usuario_id__in=[aluno.user_id for aluno in alunos],
        area_id__isnull=False,
    ).values_list("usuario_id", "area_id", "nivel_interesse")
    for usuario_id, area_id, nivel in areas:
        pesos = areas_alunos[usuario_id]
        pesos[area_id] = max(pesos.get(area_id, 0), PONTOS_AREA.get(nivel, 1))

    pontos = {}
    vagas = {}
    areas_propostas = {}
    for proposta_id in {proposta_id for proposta_id, _ in prioridades}:
        proposta = propostas_por_id[proposta_id]
        vagas[proposta_id] = [{curso.pk for curso in perfil.all()} for perfil in proposta.perfis()]
        areas_propostas[proposta_id] = {
            interesse.area_id for interesse in proposta.areadeinteresse_set.all()
        }

    for (proposta_id, aluno_id), prioridade in prioridades.items():
        aluno = alunos_por_id[aluno_id]
        cr = min(10, max(0, aluno.cr)) if isfinite(aluno.cr) else 0
        afinidade = sum(
            areas_alunos[aluno.user_id].get(area_id, 0)
            for area_id in areas_propostas[proposta_id]
        )
        # O CR aumenta em até 50% o valor de atender a preferência do estudante.
        pontos[aluno_id, proposta_id] = (
            PONTOS_PRIORIDADE[prioridade - 1] * (ESCALA_PONTOS + round(100 * cr))
            + ESCALA_PONTOS * 2 * min(afinidade, 6),
            aluno.curso2_id,
        )
    return pontos, vagas


def otimizar_grupos(alunos, propostas, limite_segundos=30):
    """Devolve uma pré-alocação viável, sujeita ao limite de tempo do CBC."""
    pontos, vagas = _carregar_preferencias(alunos, propostas)
    if not pontos:
        return ResultadoAlocacao({}, True)
    try:
        import pulp
    except ImportError as erro:
        raise ErroOtimizacao("PuLP indisponível.") from erro

    modelo = pulp.LpProblem("Grupos_Capstone", pulp.LpMaximize)
    alocar = {}
    por_aluno = defaultdict(list)
    por_proposta = defaultdict(list)
    por_vaga = defaultdict(list)
    objetivo = []

    for (aluno_id, proposta_id), (pontuacao, curso_id) in pontos.items():
        escolha = pulp.LpVariable("aluno_{}_proposta_{}".format(aluno_id, proposta_id), cat="Binary")
        alocar[aluno_id, proposta_id] = escolha
        por_aluno[aluno_id].append(escolha)
        por_proposta[proposta_id].append(escolha)
        objetivo.append(pontuacao * escolha)

        compativeis = []
        for indice, cursos in enumerate(vagas[proposta_id]):
            if curso_id in cursos:
                ocupa_vaga = pulp.LpVariable("{}_vaga_{}".format(escolha.name, indice), cat="Binary")
                compativeis.append(ocupa_vaga)
                por_vaga[proposta_id, indice].append(ocupa_vaga)
                objetivo.append(ESCALA_PONTOS * PONTOS_CURSO * ocupa_vaga)
        if compativeis:
            modelo += pulp.lpSum(compativeis) <= escolha

    for escolhas in por_aluno.values():
        modelo += pulp.lpSum(escolhas) <= 1
    for escolhas in por_vaga.values():
        modelo += pulp.lpSum(escolhas) <= 1
    for proposta_id, escolhas in por_proposta.items():
        abrir = pulp.LpVariable("abrir_{}".format(proposta_id), cat="Binary")
        quarta_vaga = pulp.LpVariable("quarta_vaga_{}".format(proposta_id), cat="Binary")
        modelo += pulp.lpSum(escolhas) == 3 * abrir + quarta_vaga
        modelo += quarta_vaga <= abrir
        objetivo.append(ESCALA_PONTOS * PONTOS_GRUPO_DE_QUATRO * quarta_vaga)

    modelo += pulp.lpSum(objetivo)
    try:
        modelo.solve(pulp.PULP_CBC_CMD(msg=False, timeLimit=limite_segundos, timeMode="elapsed"))
    except (pulp.PulpSolverError, OSError) as erro:
        raise ErroOtimizacao("Não foi possível executar o CBC.") from erro

    # O PuLP pode reportar status do problema como ótimo ao atingir o limite
    # de tempo. O status da solução distingue o incumbente do ótimo comprovado.
    if modelo.sol_status not in (pulp.LpSolutionOptimal, pulp.LpSolutionIntegerFeasible):
        raise ErroOtimizacao("O CBC não encontrou uma solução inteira dentro do limite.")

    alocacoes = {}
    tamanhos = Counter()
    for (aluno_id, proposta_id), escolha in alocar.items():
        valor = escolha.varValue
        if valor is None or min(abs(valor), abs(valor - 1)) > 1e-5:
            raise ErroOtimizacao("O CBC retornou uma alocação fracionária.")
        if valor > 0.5:
            if aluno_id in alocacoes:
                raise ErroOtimizacao("A solução atribuiu mais de uma proposta a um estudante.")
            alocacoes[aluno_id] = proposta_id
            tamanhos[proposta_id] += 1
    if not alocacoes:
        raise ErroOtimizacao("O CBC não encontrou grupos viáveis dentro do limite.")
    if any(tamanho not in (3, 4) for tamanho in tamanhos.values()):
        raise ErroOtimizacao("A solução contém um grupo com tamanho inválido.")
    return ResultadoAlocacao(alocacoes, modelo.sol_status == pulp.LpSolutionOptimal)
