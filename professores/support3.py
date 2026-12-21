#!/usr/bin/env python
"""
Desenvolvido para o Projeto Final de Engenharia.

Autor: Luciano Pereira Soares <lpsoares@insper.edu.br>
Data: 23 de Janeiro de 2025
"""

import datetime
import json
from collections import defaultdict

from django.http import HttpResponse
from django.shortcuts import render, get_object_or_404
from django.db.models import Q

from projetos.models import Banca, Encontro
from projetos.models import Coorientador, Avaliacao2, Observacao
from projetos.models import Banca, Evento, Encontro, Documento
from projetos.models import Projeto, Configuracao

from academica.support import get_nota_peso
from academica.support_notas import converte_letra

from academica.support3 import get_media_alocacao_i
from academica.support4 import get_banca_estudante
from academica.models import Exame

from projetos.models import Coorientador, Avaliacao2
from projetos.models import Banca, Evento
from projetos.models import Projeto, Configuracao

from users.models import Alocacao
from users.support import get_edicoes

def get_banca_incompleta(projeto, sigla, avaliadores):
    """Verifica se todas as avaliações da banca estão completas."""
    banca = Banca.objects.filter(projeto=projeto, tipo_evento__sigla=sigla).last()
    now = datetime.datetime.now()
    banca_incompleta = 0  # 0 se não há banca
    if banca:
        if avaliadores:  # 1 se existe banca
            if banca.membro1 and banca.membro1 not in avaliadores:
                banca_incompleta = 1
            if banca.membro2 and banca.membro2 not in avaliadores:
                banca_incompleta = 1
            if banca.membro3 and banca.membro3 not in avaliadores:
                banca_incompleta = 1

            if banca.sigla in ["BF", "BI"]:
                if banca.projeto.orientador and banca.projeto.orientador.user not in avaliadores:
                    banca_incompleta = 1

            if banca_incompleta == 1:
                if (now - banca.endDate).days > 3:  # muito atrasada
                    banca_incompleta = 3
                elif (now - banca.endDate).days > 0:  # pouco atrasada
                    banca_incompleta = 2
        else:
            banca_incompleta = 1

    return banca_incompleta, banca


# Criei esse função temporária para tratar caso a edição seja passada diretamente na URL
def resultado_projetos_intern(request, ano=None, semestre=None, professor=None):
    if request.method == "POST":
        if "edicao" in request.POST:
            edicao = request.POST["edicao"]

            projetos = Projeto.objects.all()

            if edicao != "todas":
                ano, semestre = edicao.split('.')
                projetos = projetos.filter(ano=ano, semestre=semestre)

            show_orientador = True
            if professor is not None:
                # Incluindo também se coorientação
                coorientacoes = Coorientador.objects.filter(usuario=professor.user).values_list("projeto", flat=True)
                projetos_ori = projetos.filter(orientador=professor)
                projetos_coori = projetos.filter(id__in=coorientacoes)
                projetos = projetos_ori | projetos_coori
                if projetos_coori.count() == 0:
                    show_orientador = False

            notas = {}
            nomes_relatorios = ["Relatório Intermediário", "Relatório Final"]
            for nome in nomes_relatorios:
                notas[nome] = []
            nomes_bancas = [ ("Banca Final", "BF"), ("Banca Intermediária", "BI")]
            for nome in nomes_bancas:
                notas[nome[0]] = []

            for projeto in projetos:

                alocacoes = Alocacao.objects.filter(projeto=projeto)
                
                if alocacoes:

                    primeira = alocacoes.first()
                    medias = get_media_alocacao_i(primeira)

                    if ("peso_grupo_inter" in medias) and (medias["peso_grupo_inter"] is not None) and (medias["peso_grupo_inter"] > 0):
                        nota = medias["nota_grupo_inter"]/medias["peso_grupo_inter"]
                        nota_incompleta = 0  # Nota entregue
                        notas["Relatório Intermediário"].append({"conceito": "{0}".format(converte_letra(nota, espaco="&nbsp;")),
                                                "nota_texto": "{0:5.2f}".format(nota),
                                                "nota": nota,
                                                "certificacao": "",
                                                    "nota_incompleta": nota_incompleta})                    
                    else:

                        evento_r = Evento.get_evento(sigla="ERI", ano=projeto.ano, semestre=projeto.semestre)  # Entrega do Relatório Intermediário (Grupo e Individual)
                        evento_b = Evento.get_evento(sigla="BI", ano=projeto.ano, semestre=projeto.semestre)  # Bancas Intermediárias

                        if evento_r:
                            atraso_r = (datetime.date.today() - evento_r.endDate).days
                            atraso_b = (datetime.date.today() - evento_b.endDate).days
                            if  atraso_b > 7:  # muito atrasada
                                nota_incompleta = 3
                            elif atraso_r > 0:  # pouco atrasada
                                nota_incompleta = 2
                            elif atraso_r == 0:  # No dia
                                nota_incompleta = 1
                            else:  # Antes do prazo
                                nota_incompleta = 0
                        else:
                            nota_incompleta = 0  # Sem evento
                        notas["Relatório Intermediário"].append({"conceito": "&nbsp;-&nbsp;",
                                                    "nota_texto": "",
                                                    "nota": 0,
                                                    "certificacao": "",
                                                    "nota_incompleta": nota_incompleta})

                    if ("peso_grupo_final" in medias) and (medias["peso_grupo_final"] is not None) and (medias["peso_grupo_final"] > 0):
                        nota = medias["nota_grupo_final"]/medias["peso_grupo_final"]
                        nota_incompleta = 0  # Nota entregue
                        notas["Relatório Final"].append({"conceito": "{0}".format(converte_letra(nota, espaco="&nbsp;")),
                                                "nota_texto": "{0:5.2f}".format(nota),
                                                "nota": nota,
                                                "certificacao": "",
                                                "nota_incompleta": nota_incompleta})                    
                    else:

                        evento_r = Evento.get_evento(sigla="ERF", ano=projeto.ano, semestre=projeto.semestre)  # Entrega do Relatório Final (Grupo e Individual)
                        evento_b = Evento.get_evento(sigla="BF", ano=projeto.ano, semestre=projeto.semestre)  # Bancas Finais

                        if evento_r:
                            atraso_r = (datetime.date.today() - evento_r.endDate).days
                            atraso_b = (datetime.date.today() - evento_b.endDate).days
                            if  atraso_b > 7:  # muito atrasada
                                nota_incompleta = 3
                            elif atraso_r > 0:  # pouco atrasada
                                nota_incompleta = 2
                            elif atraso_r == 0:  # No dia
                                nota_incompleta = 1
                            else:  # Antes do prazo
                                nota_incompleta = 0
                        else:
                            nota_incompleta = 0  # Sem evento
                        notas["Relatório Final"].append({"conceito": "&nbsp;-&nbsp;",
                                                    "nota_texto": "",
                                                    "nota": 0,
                                                    "certificacao": "",
                                                    "nota_incompleta": nota_incompleta})
 
                else:
                    notas["Relatório Intermediário"].append(("&nbsp;-&nbsp;", None, 0))
                    notas["Relatório Final"].append(("&nbsp;-&nbsp;", None, 0))
                
                for titulo_aval in nomes_bancas:
                    exame = Exame.objects.get(titulo=titulo_aval[0])
                    aval_b = Avaliacao2.objects.filter(projeto=projeto, exame=exame)  # Por Bancas
                    banca_info = get_banca_estudante(aval_b, ano=projeto.ano, semestre=projeto.semestre)
                    nota_b = banca_info["media"]
                    peso = banca_info["peso"]
                    avaliadores = banca_info["avaliadores"]


                    nota_incompleta, _ = get_banca_incompleta(projeto=projeto, sigla=titulo_aval[1], avaliadores=avaliadores)

                    if peso is not None:
                        notas[titulo_aval[0]].append({"conceito": "{0}".format(converte_letra(nota_b, espaco="&nbsp;")),
                                                    "nota_texto": "{0:5.2f}".format(nota_b),
                                                    "nota": nota_b,
                                                    "certificacao": "",
                                                    "nota_incompleta": nota_incompleta})                    
                    else:
                        notas[titulo_aval[0]].append({"conceito": "&nbsp;-&nbsp;",
                                                    "nota_texto": "",
                                                    "nota": 0,
                                                    "certificacao": "",
                                                    "nota_incompleta": nota_incompleta})

            tabela = zip(projetos,
                         notas["Relatório Intermediário"],
                         notas["Relatório Final"],
                         notas["Banca Intermediária"],
                         notas["Banca Final"],
                        #  notas["Falconi"],
                         )

            context = {
                    "tabela": tabela,
                    "edicao": edicao,
                    "show_orientador": show_orientador,
                }

        else:
            return HttpResponse("Algum erro não identificado.", status=401)

    else:
        edicoes = get_edicoes(Projeto)[0]

        if ano and semestre:
            selecionada_edicao = str(ano) + "." + str(semestre)
        else:
            configuracao = get_object_or_404(Configuracao)
            selecionada_edicao = "{0}.{1}".format(configuracao.ano, configuracao.semestre)

        informacoes = [
            ("#ProjetosTable tr > *:nth-child(2)", "Período", "Semester"),
            ("#ProjetosTable tr > *:nth-child(3)", "Orientador", "Advisor"),
            ("""#ProjetosTable tr > *:nth-child(4),
                #ProjetosTable tr > *:nth-child(5),
                #ProjetosTable tr > *:nth-child(6),
                #ProjetosTable tr > *:nth-child(7)""", "Notas", "Grades"),
            (".grupo", "Grupo", "Group"),
            (".email", "e-mail", "e-mail", "grupo"),
            (".curso", "curso", "program", "grupo"),
        ]

        context = {
            "titulo": {"pt": "Resultado dos Projetos", "en": "Projects Results"},
            "edicoes": edicoes,
            "selecionada_edicao": selecionada_edicao,
            "informacoes": informacoes,
        }

    return render(request, "professores/resultado_projetos.html", context)


def puxa_encontros(edicao):
    """Puxa os encontros/mentorias de acordo com a edição selecionada."""
    projeto = None
    encontros = Encontro.objects.all().order_by("startDate")
    if edicao == "todas":
        pass  # segue com encontros
    elif edicao == "proximas":
        hoje = datetime.date.today()
        encontros = encontros.filter(startDate__gt=hoje)
    elif '.' in edicao:
        ano, semestre = map(int, edicao.split('.'))

        encontros = encontros.filter(startDate__year=ano)
        if semestre == 1:
            encontros = encontros.filter(startDate__month__lt=8)
        else:
            encontros = encontros.filter(startDate__month__gt=7)
    else:
        projeto = get_object_or_404(Projeto, id=edicao)
        encontros = encontros.filter(projeto=projeto)

    # checando se projetos atuais tem banca marcada
    configuracao = get_object_or_404(Configuracao)
    sem_dinamicas = Projeto.objects.filter(ano=configuracao.ano,
                                    semestre=configuracao.semestre)
    for encontro in encontros:
        if encontro.projeto:
            sem_dinamicas = sem_dinamicas.exclude(id=encontro.projeto.id)

    context = {
        "encontros": encontros,
        "sem_dinamicas": sem_dinamicas,
        "projeto": projeto,
        "edicao": edicao,
    }
    return context


def _otimiza_bancas(queryset):
    """Carrega de uma vez os relacionamentos exibidos na lista de bancas."""
    return queryset.select_related(
        "tipo_evento",
        "membro1",
        "membro2",
        "membro3",
        "projeto__proposta__organizacao",
        "projeto__orientador__user",
        "alocacao__aluno__user",
        "alocacao__aluno__curso2",
        "alocacao__projeto__proposta__organizacao",
        "alocacao__projeto__orientador__user",
    ).prefetch_related(
        "projeto__coorientador_set__usuario",
        "projeto__alocacao_set__aluno__user",
        "projeto__alocacao_set__aluno__curso2",
        "alocacao__projeto__coorientador_set__usuario",
        "alocacao__projeto__alocacao_set__aluno__user",
        "alocacao__projeto__alocacao_set__aluno__curso2",
    )


def puxa_bancas(edicao, tipo_banca=None):
    """Puxa as bancas de acordo com a edição selecionada e tipo de banca."""
    sem_banca = []
    sem_banca_avancado = []
    projeto = None
    configuracao = get_object_or_404(Configuracao)
    
    if edicao == "proximas":
        # Coletando bancas agendadas a partir de hoje
        hoje = datetime.date.today()
        bancas = Banca.objects.filter(startDate__gt=hoje).order_by("startDate")

        # checando se projetos atuais tem banca marcada
        projetos = Projeto.objects.filter(ano=configuracao.ano, semestre=configuracao.semestre)
        projetos_agendados = set()
        for projeto_id, projeto_alocacao_id in bancas.values_list(
                "projeto_id", "alocacao__projeto_id"):
            if projeto_id:
                projetos_agendados.add(projeto_id)
            if projeto_alocacao_id:
                projetos_agendados.add(projeto_alocacao_id)
        sem_banca = projetos.exclude(id__in=projetos_agendados).filter(avancado__isnull=True)
        sem_banca_avancado = projetos.exclude(id__in=projetos_agendados).filter(avancado__isnull=False)

    elif edicao == "todas":
        bancas = Banca.objects.all().order_by("startDate")

    elif '.' in edicao:
        ano, semestre = map(int, edicao.split('.'))
        if semestre == 1:
            month_filter = Q(startDate__year=ano, startDate__month__lt=8)
        else:
            month_filter = Q(startDate__year=ano, startDate__month__gt=7)
        
        bancas = Banca.objects.filter(
            Q(projeto__ano=ano, projeto__semestre=semestre) |
            Q(alocacao__projeto__ano=ano, alocacao__projeto__semestre=semestre) |
            month_filter
        ).order_by("startDate")

    else:
        projeto = get_object_or_404(Projeto, id=edicao)
        bancas = Banca.objects.filter(projeto=projeto).order_by("startDate")

    # Aplica filtro de tipo de banca se fornecido
    if tipo_banca and tipo_banca != "todos":
        # Remove o prefixo "b_" se presente
        tipo_sigla = tipo_banca.replace("b_", "")
        bancas = bancas.filter(tipo_evento__sigla=tipo_sigla)
    
    bancas = _otimiza_bancas(bancas)

    context = {
        "bancas": bancas,
        "sem_banca": sem_banca,
        "sem_banca_avancado": sem_banca_avancado,
        "projeto": projeto,
        "edicao": edicao,
    }
    return context


def calculate_allocation_statistics(projetos, horarios_struct):
    """
    Calcula estatísticas consolidadas de alocação de horários dos estudantes.
    
    Args:
        projetos: QuerySet de Projeto
        horarios_struct: Lista de tuplas (inicio, fim, dark) de Estrutura.loads("Horarios Semanais")
        
    Returns:
        dict com:
        - alunos: lista de dicts com info por aluno
        - projetos: lista de dicts com info consolidada por projeto
        - histogram_alunos: distribuição de horas dos alunos
        - histogram_projetos: distribuição de horas juntos dos projetos
    """
    alunos_stats = []
    projetos_stats = []
    
    # Criar mapa de índices diurnos (dark=False)
    indices_diurnos = set()
    for idx, (inicio, fim, dark) in enumerate(horarios_struct):
        if not dark:
            indices_diurnos.add(idx)
    
    # Histogramas
    horas_alunos = []  # Para calcular distribuição depois
    horas_projetos = []  # Para calcular distribuição depois
    
    for projeto in projetos:
        alocacoes = Alocacao.objects.filter(projeto=projeto).order_by(
            'aluno__user__first_name', 'aluno__user__last_name'
        )
        
        num_alunos = alocacoes.count()
        
        # Calcular horas juntos (todos trabalham simultaneamente)
        horas_juntos_count = 0
        if alocacoes.exists() and alocacoes.count() > 0:
            # Para cada slot horário, verificar se TODOS têm alocado
            for dia in range(5):  # Segunda a sexta
                for hora in range(len(horarios_struct)):
                    todos_tem = True
                    
                    for alocacao in alocacoes:
                        if not alocacao.horarios:
                            todos_tem = False
                            break
                        
                        try:
                            horarios_json = json.loads(alocacao.horarios)
                            if [dia, hora] not in horarios_json:
                                todos_tem = False
                                break
                        except (json.JSONDecodeError, TypeError):
                            todos_tem = False
                            break
                    
                    if todos_tem:
                        horas_juntos_count += 1
        
        # Converter blocos para horas (2 horas por bloco)
        horas_juntos = horas_juntos_count * 2
        horas_projetos.append(horas_juntos)
        
        # Processar cada aluno
        for alocacao in alocacoes:
            horas_diurno = 0
            horas_total = 0
            status = "não_preenchido"
            
            if alocacao.horarios:
                try:
                    horarios_json = json.loads(alocacao.horarios)
                    horarios_blocos_diurnos = 0
                    horarios_blocos_totais = 0
                    
                    for dia, hora in horarios_json:
                        horarios_blocos_totais += 1
                        if hora in indices_diurnos:
                            horarios_blocos_diurnos += 1
                    
                    # Converter blocos para horas (2h por bloco)
                    horas_diurno = horarios_blocos_diurnos * 2
                    horas_total = horarios_blocos_totais * 2
                    horas_alunos.append(horas_diurno)
                    
                    # Determinar status
                    if horas_diurno < 22:
                        status = "abaixo_minimo"
                    else:
                        status = "compliant"
                        
                except (json.JSONDecodeError, TypeError):
                    status = "não_preenchido"
            
            alunos_stats.append({
                'projeto': projeto,
                'aluno': alocacao.aluno,
                'email': alocacao.aluno.user.email,
                'externo': alocacao.aluno.externo,
                'orientador': projeto.orientador,
                'status': status,
                'horas_diurno': horas_diurno,
                'horas_total': horas_total,
            })
        
        projetos_stats.append({
            'projeto': projeto,
            'num_alunos': num_alunos,
            'horas_juntos': horas_juntos,
        })
    
    # Criar histogramas
    # Histograma de alunos (faixas de horas diurno)
    histogram_alunos = {
        '0h': {'count': 0, 'alunos': []},
        '0-4h': {'count': 0, 'alunos': []},
        '4-8h': {'count': 0, 'alunos': []},
        '8-12h': {'count': 0, 'alunos': []},
        '12-16h': {'count': 0, 'alunos': []},
        '16-20h': {'count': 0, 'alunos': []},
        '20-22h': {'count': 0, 'alunos': []},
        '22h+': {'count': 0, 'alunos': []},
    }
    
    # Preencher histograma de alunos com detalhes
    for aluno_stat in alunos_stats:
        h = aluno_stat['horas_diurno']
        nome = aluno_stat['aluno'].user.get_full_name()
        
        if 0 == h:
            histogram_alunos['0h']['count'] += 1
            histogram_alunos['0h']['alunos'].append(nome)
        if 0 < h < 4:
            histogram_alunos['0-4h']['count'] += 1
            histogram_alunos['0-4h']['alunos'].append(nome)
        elif 4 <= h < 8:
            histogram_alunos['4-8h']['count'] += 1
            histogram_alunos['4-8h']['alunos'].append(nome)
        elif 8 <= h < 12:
            histogram_alunos['8-12h']['count'] += 1
            histogram_alunos['8-12h']['alunos'].append(nome)
        elif 12 <= h < 16:
            histogram_alunos['12-16h']['count'] += 1
            histogram_alunos['12-16h']['alunos'].append(nome)
        elif 16 <= h < 20:
            histogram_alunos['16-20h']['count'] += 1
            histogram_alunos['16-20h']['alunos'].append(nome)
        elif 20 <= h < 22:
            histogram_alunos['20-22h']['count'] += 1
            histogram_alunos['20-22h']['alunos'].append(nome)
        elif h >= 22:
            histogram_alunos['22h+']['count'] += 1
            histogram_alunos['22h+']['alunos'].append(nome)
    
    # Histograma de projetos (faixas de horas juntos)
    histogram_projetos = {
        '0-2h': {'count': 0, 'projetos': []},
        '2-4h': {'count': 0, 'projetos': []},
        '4-6h': {'count': 0, 'projetos': []},
        '6-8h': {'count': 0, 'projetos': []},
        '8h+': {'count': 0, 'projetos': []},
    }

    for proj_stat in projetos_stats:
        h = proj_stat['horas_juntos']
        nome = proj_stat['projeto'].get_titulo_org()

        if 0 <= h < 2:
            histogram_projetos['0-2h']['count'] += 1
            histogram_projetos['0-2h']['projetos'].append(nome)
        elif 2 <= h < 4:
            histogram_projetos['2-4h']['count'] += 1
            histogram_projetos['2-4h']['projetos'].append(nome)
        elif 4 <= h < 6:
            histogram_projetos['4-6h']['count'] += 1
            histogram_projetos['4-6h']['projetos'].append(nome)
        elif 6 <= h < 8:
            histogram_projetos['6-8h']['count'] += 1
            histogram_projetos['6-8h']['projetos'].append(nome)
        elif h >= 8:
            histogram_projetos['8h+']['count'] += 1
            histogram_projetos['8h+']['projetos'].append(nome)
    
    return {
        'alunos': alunos_stats,
        'projetos': projetos_stats,
        'histogram_alunos': histogram_alunos,
        'histogram_projetos': histogram_projetos,
    }



class ListaComFirstLast(list):
    """Lista pequena que preserva a interface first/last usada nas templates."""

    def first(self):
        return self[0] if self else None

    def last(self):
        return self[-1] if self else None


def _filtra_entregas_precarregadas(composicoes, projeto, eventos_cache):
    """Monta entregas em bloco para evitar milhares de queries na listagem geral."""

    if projeto.orientador:
        orientador = projeto.orientador.user
    else:
        orientador = None

    tipo_documento_ids = {c.tipo_documento_id for c in composicoes if c.tipo_documento_id}
    exame_ids = {c.exame_id for c in composicoes if c.exame_id}

    documentos_por_tipo = defaultdict(ListaComFirstLast)
    if tipo_documento_ids:
        documentos = Documento.objects.filter(
            projeto=projeto,
            tipo_documento_id__in=tipo_documento_ids,
        ).select_related("usuario", "tipo_documento").order_by("id")
        for documento in documentos:
            documentos_por_tipo[documento.tipo_documento_id].append(documento)

    avaliacoes_por_exame = defaultdict(ListaComFirstLast)
    avaliacoes_por_alocacao = defaultdict(ListaComFirstLast)
    if exame_ids:
        avaliacoes = Avaliacao2.objects.filter(
            projeto=projeto,
            exame_id__in=exame_ids,
        ).select_related("objetivo", "exame", "avaliador", "alocacao").order_by("momento", "id")
        for avaliacao in avaliacoes:
            avaliacoes_por_exame[avaliacao.exame_id].append(avaliacao)
            avaliacoes_por_alocacao[
                (avaliacao.exame_id, avaliacao.avaliador_id, avaliacao.alocacao_id)
            ].append(avaliacao)

    observacoes_por_exame = defaultdict(ListaComFirstLast)
    observacoes_por_alocacao = defaultdict(ListaComFirstLast)
    if exame_ids:
        observacoes = Observacao.objects.filter(
            projeto=projeto,
            exame_id__in=exame_ids,
        ).select_related("exame", "avaliador", "alocacao").order_by("id")
        for observacao in observacoes:
            observacoes_por_exame[observacao.exame_id].append(observacao)
            observacoes_por_alocacao[
                (observacao.exame_id, observacao.avaliador_id, observacao.alocacao_id)
            ].append(observacao)

    alocacoes = [
        alocacao for alocacao in projeto.alocacao_set.all()
        if alocacao.aluno.externo is None
    ]

    entregas = []
    for composicao in composicoes:
        chave_evento = (composicao.tipo_evento_id, projeto.ano, projeto.semestre)
        if chave_evento not in eventos_cache:
            eventos_cache[chave_evento] = Evento.get_evento(
                tipo=composicao.tipo_evento,
                ano=projeto.ano,
                semestre=projeto.semestre,
            )
        evento = eventos_cache[chave_evento]

        if composicao.exame and composicao.exame.grupo:
            avaliacoes = avaliacoes_por_exame[composicao.exame_id]
            nota, peso = get_nota_peso(avaliacoes)
            entregas.append({
                "composicao": composicao,
                "evento": evento,
                "documentos": documentos_por_tipo[composicao.tipo_documento_id],
                "avaliacoes": avaliacoes,
                "nota": nota,
                "observacao": observacoes_por_exame[composicao.exame_id].last(),
            })
        else:
            alocacoes_entrega = {}
            for alocacao in alocacoes:
                chave = (
                    composicao.exame_id,
                    orientador.id if orientador else None,
                    alocacao.id,
                )
                avaliacoes = avaliacoes_por_alocacao[chave]
                nota, peso = get_nota_peso(avaliacoes)
                alocacoes_entrega[alocacao] = {
                    "documentos": ListaComFirstLast(
                        documento for documento in documentos_por_tipo[composicao.tipo_documento_id]
                        if documento.usuario_id == alocacao.aluno.user_id
                    ),
                    "avaliacoes": avaliacoes,
                    "nota": nota,
                    "observacao": observacoes_por_alocacao[chave].last(),
                }

            entregas.append({
                "composicao": composicao,
                "evento": evento,
                "alocacoes": alocacoes_entrega,
            })

    return sorted(entregas, key=lambda t: (datetime.date.today() if t["evento"] is None else t["evento"].endDate))
