#!/usr/bin/env python
"""
Desenvolvido para o Projeto Final de Engenharia.

Autor: Luciano Pereira Soares <lpsoares@insper.edu.br>
Data: 15 de Dezembro de 2020
"""

import os
import datetime
import logging
import requests
import json
import unicodedata

from collections import defaultdict
from urllib.parse import unquote

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.db import transaction
from django.db.models import Case, When, Value, F, Func, FloatField, Max, Prefetch, Q
from django.db.models.functions import Lower
from django.http import Http404, HttpResponse, HttpResponseNotFound, JsonResponse, HttpResponseForbidden
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.core.exceptions import PermissionDenied

from ratelimit.decorators import ratelimit

from .support import coleta_membros_banca, editar_banca, mensagem_orientador
from .support import recupera_orientadores_por_semestre, get_edicoes_orientador
from .support import recupera_coorientadores_por_semestre, bloqueia_avaliacao
from .support import move_avaliacoes, ver_pendencias_professor, mensagem_edicao_banca, mensagem_convite_encontro, gerar_meet_encontro
from .support3 import resultado_projetos_intern, puxa_encontros, puxa_bancas, calculate_allocation_statistics

from academica.models import Exame, Composicao, Peso
from academica.support import get_nota_peso
from academica.support4 import get_banca_estudante
from academica.support5 import filtra_composicoes
from academica.support_notas import converte_letra, converte_conceito

from administracao.models import Estrutura, Carta
from administracao.support import usuario_sem_acesso, puxa_github

from calendario.support import cria_material_documento

from documentos.models import TipoDocumento

from estudantes.models import Relato, Pares, FeedbackPares

from professores.support3 import get_banca_incompleta

from projetos.models import Coorientador, ObjetivosDeAprendizagem, Avaliacao2, Observacao, RubricaEvidenciaAvaliacao
from projetos.models import Banca, Evento, Encontro, Documento, TematicaEncontro
from projetos.models import Projeto, Configuracao, Acompanhamento
from projetos.support4 import get_objetivos_atuais_cache
from projetos.support2 import get_pares_colegas, recupera_envolvidos, anota_participacao
from projetos.messages import email, render_message, htmlizar, message_agendamento_dinamica, prepara_mensagem_email
from projetos.arquivos import le_arquivo

from users.models import PFEUser, Professor, Alocacao
from users.support import get_edicoes

from .forms import DinamicasForm, EncontroFeedbackForm
from .rubricas_evidencias import (
    RubricConfigError,
    calculate_path,
    calculate_maximum_grade,
    calculate_maximum_grades,
    calculate_rubric_recommendation,
    collect_answer_details,
    get_nodes,
    is_node_answer_valid,
    load_rubric_config,
    prune_answers_to_path,
    rubric_id_to_slug,
    rubric_state_from_json,
    rubric_state_to_json,
    update_answer,
)


# Get an instance of a logger
logger = logging.getLogger("django")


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



@login_required
@permission_required("users.altera_professor", raise_exception=True)
def index_professores(request):
    """Mostra página principal do usuário professor."""
    configuracao = get_object_or_404(Configuracao)
    pendencias = ver_pendencias_professor(request.user, configuracao.ano, configuracao.semestre)
    context = {
        "titulo": {"pt": "Área dos Professores", "en": "Professors Area"},
        "pendencias": pendencias,
    }
    if "/professores/professores" in request.path:
        return render(request, "professores/professores.html", context=context)
    else:
        return render(request, "professores/index_professor.html", context=context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def avaliacoes_pares(request, prof_id=None, proj_id=None):
    """Formulários com os projetos e relatos a avaliar do professor orientador."""
    context = {"titulo": {"pt": "Avaliações de Pares", "en": "Peer Evaluations"}}

    if prof_id and prof_id != "todos":
        orientador = get_object_or_404(Professor, pk=prof_id)
        if (orientador != request.user.professor) and (not request.user.eh_admin):  # Orientador ou Administrador
            return HttpResponse("Acesso negado.", status=401)

    if proj_id:
        projetos = Projeto.objects.filter(id=proj_id)
        if prof_id == "todos":
            if not request.user.eh_admin:
                return HttpResponse("Acesso negado.", status=401)
        else:
            projetos = projetos.filter(orientador=orientador)
        context["projetos"] = projetos
        
    elif request.method == "POST":
        
        projetos = Projeto.objects.filter(ano__gte=2023)  # 2023 é o ano que comecou a avaliacao de pares no sistema do PFE
        
        if prof_id:
            if prof_id == "todos":
                if not request.user.eh_admin:
                    return HttpResponse("Acesso negado.", status=401)
            else:
                projetos = projetos.filter(orientador=orientador)
        else:
            projetos = projetos.filter(orientador=request.user.professor)

        edicao = request.POST.get("edicao")

        if edicao and edicao != "todas":
            ano, semestre = edicao.split('.')
            projetos = projetos.filter(ano=ano, semestre=semestre)
        elif not edicao:
            return HttpResponse("Algum erro não identificado.", status=401)
            
        context["projetos"] = projetos

    else:
        context["edicoes"], ano, semestre = get_edicoes(Pares)
        context["selecionada_edicao"] = f"{ano}.{semestre}"
    
    context["administracao"] = request.user.eh_admin

    return render(request, "professores/avaliacoes_pares.html", context=context)



@login_required
@permission_required("users.view_administrador", raise_exception=True)
def analise_pares(request):
    """Mostra as notas recebidas por cada estudante nas avaliações de pares."""
    context = {"titulo": {"pt": "Análise de Avaliações de Pares", "en": "Peer Evaluation Analysis"}}

    if request.method != "POST":
        context["edicoes"], ano, semestre = get_edicoes(Projeto, minimo="2023.1")
        if context["edicoes"]:
            context["selecionada_edicao"] = f"{ano}.{semestre}"
        return render(request, "professores/analise_pares.html", context=context)

    edicao = request.POST.get("edicao", "")
    projetos = Projeto.objects.filter(ano__gte=2023).select_related(
        "proposta__organizacao", "proposta__colaboracao", "avancado", "orientador__user",
    )
    if edicao != "todas":
        try:
            ano, semestre = map(int, edicao.split("."))
        except ValueError:
            return HttpResponse("Edição inválida.", status=400)
        projetos = projetos.filter(ano=ano, semestre=semestre)

    criterios = ("entrega", "iniciativa", "comunicacao")
    notas_recebidas = Prefetch(
        "projeto_alocado_pares_para",
        queryset=Pares.objects.only("alocacao_para", "tipo", *criterios).order_by("momento", "pk"),
        to_attr="avaliacoes_recebidas",
    )
    alocacoes = (
        Alocacao.objects.select_related("aluno__user")
        .order_by(Lower("aluno__user__first_name"), Lower("aluno__user__last_name"), "pk")
        .prefetch_related(notas_recebidas)
    )
    projetos = projetos.prefetch_related(Prefetch("alocacao_set", queryset=alocacoes))

    for projeto in projetos:
        for alocacao in projeto.alocacao_set.all():
            tipos = {avaliacao.tipo for avaliacao in alocacao.avaliacoes_recebidas}
            alocacao.tem_intermediaria = 0 in tipos
            alocacao.tem_final = 1 in tipos
            alocacao.notas_pares = []
            for criterio in criterios:
                notas_por_tipo = defaultdict(list)
                for avaliacao in alocacao.avaliacoes_recebidas:
                    nota = getattr(avaliacao, criterio)
                    if nota is not None:
                        tipo = avaliacao.tipo if avaliacao.tipo in (0, 1) else None
                        notas_por_tipo[tipo].append(nota)

                total_notas = sum(len(notas) for notas in notas_por_tipo.values())
                soma_notas = sum(sum(notas) for notas in notas_por_tipo.values())
                media = soma_notas / total_notas if total_notas else None
                alocacao.notas_pares.append({
                    "intermediarias": notas_por_tipo[0],
                    "finais": notas_por_tipo[1],
                    "sem_etapa": notas_por_tipo[None],
                    "media": media,
                    "abaixo_do_limite": media is not None and media < 2,
                })
            alocacao.com_nota_baixa = any(nota["abaixo_do_limite"] for nota in alocacao.notas_pares)

    context.update(projetos=projetos, edicao_analisada=edicao)
    return render(request, "professores/analise_pares.html", context=context)



@login_required
@permission_required("users.altera_professor", raise_exception=True)
def avaliar_entregas(request, prof_id=None):
    """Página para fazer e ver avaliação de entregas dos estudantes."""

    # Identifica o professor
    professor = None
    if prof_id:
        if prof_id == "todos":
            if not request.user.eh_admin:  # Administrador
                raise PermissionDenied("Sem acesso a estes projetos.")
        else:
            professor = get_object_or_404(Professor, pk=prof_id)
    else:
        professor = request.user.professor

    # Identifica o projeto, se houver
    projeto_id = request.GET.get("projeto", None)

    if request.method == "POST":

        alocacoes_prefetch = Prefetch(
            "alocacao_set",
            queryset=Alocacao.objects.select_related("aluno__user", "aluno__curso2"),
        )
        projetos = Projeto.objects.select_related(
            "proposta__organizacao",
            "orientador__user",
        ).prefetch_related(alocacoes_prefetch)

        # Se projeto especificado
        if projeto_id:
            edicao = None
            projetos = projetos.filter(id=projeto_id)
            if (projetos.first().orientador != request.user.professor) and (not request.user.eh_admin):
                raise PermissionDenied("Sem acesso a este projeto.")

        else:
            # Filtrando projetos conforme o professor orientador
            if prof_id is not None:
                if prof_id != "todos":
                    if (professor != request.user.professor) and (not request.user.eh_admin):
                        raise PermissionDenied("Sem acesso a estes projetos.")
                    projetos = projetos.filter(orientador=professor)
            else:
                projetos = projetos.filter(orientador=professor)

            # Filtrando projetos conforme a edição
            edicao = request.POST.get("edicao", None)
            if edicao and edicao != "todas":
                try:
                    ano, semestre = map(int, edicao.split('.'))
                    projetos = projetos.filter(ano=ano, semestre=semestre)
                except ValueError:
                    return HttpResponse("Edição inválida.", status=400)

        # Coletando entregas por projeto
        coordenacao = get_object_or_404(Configuracao).coordenacao.user == request.user
        composicoes = Composicao.objects.filter(
            Q(entregavel=True) | Q(coordenacao=coordenacao)
        ).select_related("exame", "tipo_documento", "tipo_evento")
        composicoes_cache = {}
        eventos_cache = {}
        avaliacoes = []
        for projeto in projetos:

            chave_composicoes = (projeto.ano, projeto.semestre)
            if chave_composicoes not in composicoes_cache:
                composicoes_cache[chave_composicoes] = list(
                    filtra_composicoes(composicoes, projeto.ano, projeto.semestre)
                )

            avaliacoes.append((
                projeto, _filtra_entregas_precarregadas(composicoes_cache[chave_composicoes], projeto, eventos_cache)
            ))

        context = {
            "avaliacoes": avaliacoes,
            "edicao": edicao,
            "prazo_avaliar": -int(get_object_or_404(Configuracao).prazo_avaliar),
            "hoje": datetime.date.today(),
        }

    else:
        
        configuracao = get_object_or_404(Configuracao)
        if projeto_id:
            edicoes = None
        elif professor and prof_id != "todos":
            edicoes = get_edicoes_orientador(professor, configuracao)[0]
        else:
            edicoes = get_edicoes(Projeto)[0]

        # Coletando os tipos de entregas que podem ser avaliadas
        exames = sorted(
            {
                c.exame
                for c in Composicao.objects.filter(entregavel=True).select_related("exame")
                if c.exame
            },
            key=lambda exame: ((exame.titulo or "").casefold(), exame.titulo or "", exame.pk),
        )

        selecionada_edicao = f"{configuracao.ano}.{configuracao.semestre}"
        edicao = request.GET.get("edicao", None)
        if edicao:
            if edicao == "todas":
                selecionada_edicao = "todas"
            else:
                try:
                    ano, semestre = map(int, edicao.split('.'))
                    selecionada_edicao = f"{ano}.{semestre}"
                except ValueError:
                    raise PermissionDenied("Acesso negado.")        
        if edicoes and selecionada_edicao not in edicoes:  # Precisa estar entre as possíveis
            selecionada_edicao = None
        
        base_url = reverse("avaliar_entregas")
        endpoints = [
            {"path": f"{base_url}{{valor}}", "method": "GET", "description": "acessa o cadastro do professor com id igual a valor."},
            {"path": f"{base_url}?edicao={{valor}}", "method": "GET", "description": "seleciona a edição dos projetos a ser apresentado. Exemplo: selecao=2023.1"},
            {"path": f"{base_url}?edicao=todas", "method": "GET", "description": "seleciona todas as edições."},
            {"path": f"{base_url}?projeto={{valor}}", "method": "GET", "description": "seleciona o projeto com id igual a valor."},
        ]

        context = {
                "titulo": {"pt": "Avaliar Entregas", "en": "Evaluate Deliveries"},
                "edicoes": edicoes,
                "selecionada_edicao": selecionada_edicao,
                "tipos_entregas": exames if (prof_id=="todos") else None,
                "endpoints": json.dumps(endpoints),
            }

    return render(request, "professores/avaliar_entregas.html", context=context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def aulas_tabela(request):
    """Lista todas as aulas agendadas, conforme periodo pedido."""
    if request.method == "POST":
        if "edicao" in request.POST:
            edicao = request.POST["edicao"]

            if edicao == "todas":
                aulas = Evento.objects.filter(tipo_evento__sigla="A")
            else:
                ano, semestre = edicao.split('.')
                if semestre == "1/2":
                    aulas = Evento.objects.filter(tipo_evento__sigla="A", endDate__year=ano)
                elif semestre == '1':
                    aulas = Evento.objects.filter(tipo_evento__sigla="A", endDate__year=ano, endDate__month__lt=7)
                else:  # semestre == '2':
                    aulas = Evento.objects.filter(tipo_evento__sigla="A", endDate__year=ano, endDate__month__gt=6)

        cabecalhos = [{"pt": "Nome", "en": "Name"},
                      {"pt": "e-mail", "en": "e-mail"},
                      {"pt": "Aula/Data", "en": "Class/Date"}]
        context = {
            "aulas": aulas,
            "cabecalhos": cabecalhos,
            }

    else:
        context = {
            "titulo": { "pt": "Alocação em Aulas", "en": "Class Allocation" },
            "edicoes": get_edicoes(Projeto, anual=True)[0],
            }

    return render(request, "professores/aulas_tabela.html", context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def avaliar_bancas(request, prof_id=None):
    """Visualiza os resultados das bancas de um projeto."""

    if request.method == "POST":
        edicao = request.POST.get("edicao")
        if not edicao:
            return HttpResponse("Erro ao carregar dados.", status=401)

        if prof_id and request.user.eh_admin:  # Administrador
            professor = get_object_or_404(Professor, pk=prof_id)
        else:
            professor = request.user.professor

        bancas = Banca.get_bancas_com_membro(professor.user).order_by("tipo_evento__sigla", "startDate")

        # Filtra por edição se necessário
        if edicao != "todas":
            ano, semestre = edicao.split('.')
            bancas = bancas.filter(
                Q(projeto__ano=ano, projeto__semestre=semestre) |
                Q(alocacao__projeto__ano=ano, alocacao__projeto__semestre=semestre)
            )
        
        context = {
            "objetivos": ObjetivosDeAprendizagem.objects.all(),
            "bancas": bancas,
            "hoje": datetime.datetime.now(),
        }
    else:
        configuracao = get_object_or_404(Configuracao)
        context = {
            "titulo": {"pt": "Avaliar Bancas", "en": "Evaluate Examination Boards"},
            "edicoes": get_edicoes(Projeto)[0],
            "selecionada_edicao": f"{configuracao.ano}.{configuracao.semestre}",
        }
    
    return render(request, "professores/resultado_bancas.html", context=context)


@transaction.atomic
def banca(request, slug):
    """Somente ve a banca, sem edição."""
    banca = get_object_or_404(Banca, slug=slug)

    if banca.sigla == "BI":  # (1, "intermediaria"),
        tipo_documento = TipoDocumento.objects.filter(nome="Apresentação da Banca Intermediária") | TipoDocumento.objects.filter(nome="Relatório Intermediário de Grupo")
    elif banca.sigla == "BF":  # (0, "final"),
        tipo_documento = TipoDocumento.objects.filter(nome="Apresentação da Banca Final") | TipoDocumento.objects.filter(nome="Relatório Final de Grupo")
    elif banca.sigla == "F":  # (2, "falconi"),
        # Reaproveita o tipo de documento da banca final
        tipo_documento = TipoDocumento.objects.filter(nome="Apresentação da Banca Final") | TipoDocumento.objects.filter(nome="Relatório Final de Grupo")
    elif banca.sigla == "P":  # (3, "probation"),
        # Reaproveita o tipo de documento da banca final
        tipo_documento = TipoDocumento.objects.filter(nome="Relatório para Probation") | TipoDocumento.objects.filter(nome="Apresentação da Banca Final") | TipoDocumento.objects.filter(nome="Relatório Final de Grupo")
    else:
        tipo_documento = None
    
    if tipo_documento:
        documentos = Documento.objects.filter(tipo_documento__in=tipo_documento, projeto=banca.projeto)
        if banca.alocacao and banca.alocacao.projeto:
            documentos = documentos | Documento.objects.filter(tipo_documento__in=tipo_documento, projeto=banca.alocacao.projeto)
        documentos = documentos.order_by("tipo_documento", "-data")
    else:
        documentos = None

    context = {
        "titulo": {"pt": "Banca", "en": "Examination Board"},
        "banca": banca,
        "documentos": documentos,
        "bloqueado": True,
    }

    return render(request, "professores/banca_ver.html", context)


# Qualquer um consegue acessar, mesmo não logado
@ratelimit(key="ip", rate="5/m", block=False)
def encontro_feedback(request, pk): 
    """Cria uma tela para preencher feedbacks das mentorias."""
    encontro = get_object_or_404(Encontro, pk=pk)
    if not encontro.projeto:
        return HttpResponseNotFound("<h1>Nenhum Projeto foi definido para esse encontro/mentoria!</h1>")

    envolvidos = recupera_envolvidos(encontro.projeto, encontro=encontro, filtro=['E'])

    if request.method == "POST":
        form = EncontroFeedbackForm(request.POST, request.FILES, encontro=encontro)
        if not form.is_valid():
            context = {
                "titulo": {"pt": "Feedback de Mentoria", "en": "Mentoring Feedback"},
                "encontro": encontro,
                "envolvidos": {encontro.projeto.id: envolvidos},
                "form": form,
                "errors": form.errors,
            }
            return render(request, "professores/encontro_feedback.html", context=context)

        # Salva as observações
        encontro.observacoes_estudantes = form.cleaned_data.get("observacoes_estudantes", "")
        encontro.observacoes_orientador = form.cleaned_data.get("observacoes_orientador", "")

        if form.cleaned_data.get("anexo_estudantes"):
            documento = cria_material_documento(request, "anexo_estudantes", sigla="AME", confidencial=True,
                                                projeto=encontro.projeto, usuario=request.user,
                                                prefix="anot_ment_"+str(request.user.first_name)+"_")
            if documento:
                documento.anotacao = encontro.tematica.nome + " - Anotações de Mentoria - " + encontro.projeto.get_titulo_org()
                documento.save()
                encontro.anexo_estudantes = documento

        if form.cleaned_data.get("anexo_orientador"):
            documento = cria_material_documento(request, "anexo_orientador", sigla="AMO", confidencial=True,
                                                projeto=encontro.projeto, usuario=request.user,
                                                prefix="anot_ment_"+str(request.user.first_name)+"_")
            if documento:
                documento.anotacao = encontro.tematica.nome + " - Anotações de Mentoria - " + encontro.projeto.get_titulo_org()
                documento.save()
                encontro.anexo_orientador = documento

        encontro.save()

        participantes = anota_participacao(request.POST, encontro=encontro)

        if "enviar_mensagem" in request.POST:
            # Mensagem para facilitador + orientador + coordenação
            subject = "Capstone | Anotações de Mentoria - " + encontro.projeto.get_titulo_org()
            configuracao = get_object_or_404(Configuracao)

            recipient_list = list(filter(None, [
                getattr(encontro.facilitador, "email", None),
                getattr(encontro.projeto and encontro.projeto.orientador and encontro.projeto.orientador.user, "email", None),
                getattr(configuracao and configuracao.coordenacao and configuracao.coordenacao.user, "email", None)
            ]))

            context_email = {
                "encontro": encontro,
                "participantes": participantes,
                "configuracao": configuracao,
                "request": request,
            }

            if recipient_list:
                mensagem = render_message("Anotações de Mentoria", context_email)
                email(subject, recipient_list, mensagem)

            # mensagem para os estudantes
            recipient_list_estudantes = []
            if encontro.observacoes_estudantes or encontro.anexo_estudantes:
                alocacoes = encontro.projeto.get_alocacoes()
                recipient_list_estudantes = list(filter(None, [
                    alocacao.aluno.user.email for alocacao in alocacoes
                ]))

                if recipient_list_estudantes:
                    mensagem_estudantes = render_message("Anotações de Mentoria Estudantes", context_email)
                    email(subject, recipient_list_estudantes, mensagem_estudantes)

            if request.user.is_authenticated:
                destinatarios = ", ".join(recipient_list + recipient_list_estudantes)
                messages.success(request,"Observações da mentoria enviadas para: " + destinatarios,extra_tags="lang-pt")
                messages.success(request,"Mentoring notes sent to: " + destinatarios, extra_tags="lang-en")
                return redirect("dinamicas_lista")
            else:
                context = {"mensagem": {"pt": "Observações Enviadas, Obrigado", "en": "Notes Sent, Thank you"}}
                return render(request, "generic_ml.html", context=context)
            
        context = {"mensagem": {"pt": "Observações Salvas, Obrigado", "en": "Notes Saved, Thank you"}}
        return render(request, "generic_ml.html", context=context)

    # GET request - inicializa form com dados existentes
    initial_data = {
        "observacoes_estudantes": encontro.observacoes_estudantes or "",
        "observacoes_orientador": encontro.observacoes_orientador or "",
        "anexo_estudantes": encontro.anexo_estudantes or None,
        "anexo_orientador": encontro.anexo_orientador or None,
    }
    if request.user.is_authenticated:
        form = EncontroFeedbackForm(initial=initial_data, encontro=encontro)
    else:
        form = EncontroFeedbackForm(encontro=encontro)

    orientacoes = {"pt": "", "en": ""}
 
    if encontro.tematica.nome == "Mentoria Profissional":
        orientacoes["pt"] = """
            Os estudantes foram instruídos a realizar uma apresentação de 10 a 15 minutos, 
            com foco nos principais desafios do projeto, explorando aspectos relacionados a um plano de negócios.
            Por favor, se possível, registre breves observações sobre como foi a apresentação.
            Além disso, por favor, indique quais membros do grupo estavam presentes.
        """
        orientacoes["en"] = """
            The students were instructed to make a 10 to 15 minute presentation,
            focusing on the main challenges of the project, exploring aspects related to a business plan.
            Please, if possible, record brief observations about how the presentation was.
            In addition, please indicate which members of the group were present.
        """

    acompanhamentos = []
    if encontro.tematica.nome[:14] == "Apoio a Grupos":
        orientacoes["pt"] = """
            Os estudantes foram instruídos de que a presença é obrigatória e de que o foco da conversa será o funcionamento do grupo,
            incluindo desafios de comunicação, dinâmica de trabalho e alinhamento de expectativas entre os membros.
        """
        orientacoes["en"] = """
            The students were instructed that attendance is mandatory and that the focus of the conversation will be the functioning of the group,
            including communication challenges, work dynamics, and alignment of expectations among members.
        """
        configuracao = get_object_or_404(Configuracao)
        if configuracao.ano == encontro.projeto.ano and configuracao.semestre == encontro.projeto.semestre:
            if encontro.projeto.semestre == 1:
                acompanhamentos = Acompanhamento.objects.filter(
                    data__year=encontro.projeto.ano,
                    data__month__lte=7,
                    autor__parceiro__organizacao=encontro.projeto.organizacao
                )
            else:
                acompanhamentos = Acompanhamento.objects.filter(
                    data__year=encontro.projeto.ano,
                    data__month__gt=7,
                    autor__parceiro__organizacao=encontro.projeto.organizacao
                )

    context = {
        "titulo": {"pt": "Feedback de Mentoria", "en": "Mentoring Feedback"},
        "projeto": encontro.projeto,
        "orientacoes": orientacoes,
        "acompanhamentos": acompanhamentos,
        "encontro": encontro,
        "envolvidos": {encontro.projeto.id: envolvidos},
        "form": form,
    }

    return render(request, "professores/encontro_feedback.html", context=context)


def _normaliza_busca(texto):
    texto = unicodedata.normalize("NFKD", texto or "")
    texto = "".join([char for char in texto if not unicodedata.combining(char)])
    return texto.lower()


def _get_banca_composicao(banca):
    exame = get_object_or_404(Exame, sigla=banca.sigla)
    composicao = Composicao.objects.filter(exame=exame, data_inicial__lte=banca.startDate).order_by("-data_inicial").first()
    pesos = Peso.objects.filter(composicao=composicao).select_related("objetivo")
    return exame, composicao, pesos


def _find_objetivo_rubrica(pesos, rubric_config):
    rubric_title = rubric_config["rubric"].get("title", "")
    rubric_id = rubric_config["rubric"].get("id", "")
    targets = [_normaliza_busca(rubric_title), _normaliza_busca(rubric_id.replace("_", " "))]
    for peso in pesos:
        objetivo = peso.objetivo
        haystack = _normaliza_busca("{0} {1}".format(objetivo.titulo, objetivo.objetivo))
        if any(target and target in haystack for target in targets):
            return objetivo
    return None


def _scale_grade_label(config, grade_id):
    for item in config["rubric"]["scale"]:
        if item["id"] == grade_id:
            return item["label"]
    return grade_id


def _allowed_grade_ids(config, maximum_grade):
    """Retorna as menções que não ultrapassam o limite configurado."""
    maximum_rank = next(
        float(grade["rank"]) for grade in config["rubric"]["scale"] if grade["id"] == maximum_grade
    )
    return [
        grade["id"] for grade in config["rubric"]["scale"]
        if float(grade["rank"]) <= maximum_rank
    ]


def _rubric_allowed_grades(banca, projeto, exame, avaliador, pesos):
    """Converte os tetos do wizard em letras permitidas na avaliação da banca."""
    record = RubricaEvidenciaAvaliacao.objects.filter(
        banca=banca, projeto=projeto, exame=exame, avaliador=avaliador,
        rubric_id="execucao_tecnica", status="draft",
    ).first()
    if not record:
        return {}
    maximum_grades = rubric_state_from_json(record.applied_caps_json, default={})
    allowed_by_maximum = {
        "I": ["I"], "D": ["I", "D"], "C": ["I", "D", "C"],
        "B": ["I", "D", "C", "B"], "A": ["I", "D", "C", "B", "A"],
        "A_PLUS": ["I", "D", "C", "CX", "B", "BX", "A", "AX"],
    }
    result = {}
    for peso in pesos:
        maximum = maximum_grades.get(peso.objetivo.titulo)
        if maximum:
            result[peso.objetivo.id] = allowed_by_maximum[maximum]
    return result


def _save_rubric_record(record, config, answers):
    answers = prune_answers_to_path(config, answers)
    path = calculate_path(config, answers)
    evidence = [
        {"question": detail["node"]["question"], "answer": detail["options"][0]["label"]}
        for detail in collect_answer_details(config, answers)
    ]

    record.schema_version = config["schema_version"]
    record.config_hash = config.get("_config_hash", "")
    record.answers_json = rubric_state_to_json(answers)
    record.path_json = rubric_state_to_json(path)
    record.evidence_json = rubric_state_to_json(evidence)
    record.dimension_results_json = rubric_state_to_json([])
    record.applied_caps_json = rubric_state_to_json(calculate_maximum_grades(config, answers))
    record.warnings_json = rubric_state_to_json([])
    record.rationale_json = rubric_state_to_json([])
    record.recommended_grade = ""
    record.final_grade = ""
    record.override_reason = ""
    record.status = "draft"
    record.save()


def rubrica_evidencias(request, slug):
    """Fluxo configurável de avaliação assistida por evidências."""

    if request.user.is_anonymous or not request.user.is_authenticated:
        resposta = """
            <h1>É necessário estar logado para página de avaliação por evidências.</h1>
            Acesso ao Formulário: <a href="{0}">{0}</a>
        """
        resposta = resposta.format(request.scheme + "://" + request.get_host() + reverse("banca_avaliar", kwargs={"slug": slug}))
        return HttpResponseForbidden(resposta)

    banca = get_object_or_404(Banca, slug=slug)
    projeto = banca.get_projeto()

    try:
        config = load_rubric_config("execucao-tecnica")
    except RubricConfigError as error:
        return HttpResponse("<h1>Configuração de rubrica inválida</h1><pre>{0}</pre>".format(error), status=500)

    exame, composicao, pesos = _get_banca_composicao(banca)
        
    objetivo = _find_objetivo_rubrica(pesos, config)
    if not objetivo:
        return HttpResponseNotFound("<h1>Objetivo de aprendizagem não encontrado para esta rubrica.</h1>")

    record = RubricaEvidenciaAvaliacao.objects.filter(
        banca=banca,
        projeto=projeto,
        alocacao=banca.alocacao,
        exame=exame,
        objetivo=objetivo,
        avaliador=request.user,
        rubric_id=config["rubric"]["id"],
        status="draft",
    ).first()
    if not record:
        record = RubricaEvidenciaAvaliacao.objects.create(
            banca=banca,
            projeto=projeto,
            alocacao=banca.alocacao,
            exame=exame,
            objetivo=objetivo,
            avaliador=request.user,
            rubric_id=config["rubric"]["id"],
            schema_version=config["schema_version"],
            config_hash=config.get("_config_hash", ""),
        )

    answers = rubric_state_from_json(record.answers_json)
    nodes = get_nodes(config)
    single_page_sliders = False
    conditional_boolean = True
    question_nodes = []
    validation_error = ""

    if request.method == "GET" and request.GET.get("restart") == "1":
        answers = {}
        _save_rubric_record(record, config, answers)
        return redirect("{0}?intro=1".format(request.path))

    if request.method == "POST":
        action = request.POST.get("action", "continue")
        current_node_id = request.POST.get("node_id") or config["rubric"]["start_node"]

        if action == "start":
            return redirect("{0}?node={1}".format(request.path, config["rubric"]["start_node"]))

        if action == "restart":
            answers = {}
            _save_rubric_record(record, config, answers)
            return redirect("{0}?intro=1".format(request.path))

        if action == "review_suggestion":
            return redirect("{0}?node={1}&review=full".format(request.path, current_node_id))

        if action == "back":
            path = calculate_path(config, answers)
            if current_node_id in path:
                current_index = path.index(current_node_id)
                if current_index == 0:
                    return redirect("{0}?intro=1".format(request.path))
                return redirect("{0}?node={1}".format(request.path, path[current_index - 1]))
            return redirect(request.path)

        if action == "submit_all" and single_page_sliders:
            submitted_answers = {}
            invalid_nodes = []
            for node in question_nodes:
                option_id = request.POST.get("answer_{0}".format(node["id"]))
                valid_option_ids = {option["id"] for option in node.get("options", [])}
                if option_id not in valid_option_ids:
                    invalid_nodes.append(node["title"])
                else:
                    submitted_answers[node["id"]] = [option_id]
            if invalid_nodes:
                validation_error = "Selecione uma opção válida para todas as afirmações."
            else:
                answers = submitted_answers
                _save_rubric_record(record, config, answers)
                return redirect("{0}?node=revisao".format(request.path))

        if action in ("continue", "save_draft"):
            node = nodes.get(current_node_id)
            selected_ids = request.POST.getlist("option")
            if node and not is_node_answer_valid(node, selected_ids):
                validation_error = "Selecione uma alternativa antes de continuar."
            elif node and node.get("type") != "review":
                answers = update_answer(config, answers, current_node_id, selected_ids)
                _save_rubric_record(record, config, answers)
                if action == "save_draft":
                    return redirect(request.path)
                path = calculate_path(config, answers)
                next_index = path.index(current_node_id) + 1 if current_node_id in path else len(path) - 1
                next_node_id = path[min(next_index, len(path) - 1)]
                if conditional_boolean and nodes[next_node_id].get("type") == "review":
                    return redirect("{0}?avaliador={1}".format(
                        reverse("banca_avaliar", kwargs={"slug": slug}), request.user.id
                    ))
                return redirect("{0}?node={1}".format(request.path, next_node_id))

        if action == "edit_answers":
            path = calculate_path(config, answers)
            return redirect("{0}?node={1}".format(request.path, path[0]))

        if action == "save_draft" and nodes.get(current_node_id, {}).get("type") == "review":
            recommendation = calculate_rubric_recommendation(config, answers)
            maximum_grade = calculate_maximum_grade(config, answers) if conditional_boolean else recommendation["recommendedGrade"]
            final_grade = request.POST.get("final_grade") or record.final_grade
            if final_grade not in _allowed_grade_ids(config, maximum_grade):
                final_grade = None
            override_reason = request.POST.get("override_reason", "")
            _save_rubric_record(record, config, answers, final_grade=final_grade, override_reason=override_reason)
            return redirect("{0}?node={1}".format(request.path, current_node_id))

        if action == "confirm":
            recommendation = calculate_rubric_recommendation(config, answers)
            maximum_grade = calculate_maximum_grade(config, answers) if conditional_boolean else recommendation["recommendedGrade"]
            final_grade = request.POST.get("final_grade")
            override_reason = request.POST.get("override_reason", "")
            if conditional_boolean and final_grade not in _allowed_grade_ids(config, maximum_grade):
                validation_error = "Escolha uma menção dentro do limite máximo permitido pelas evidências."
            elif final_grade == "A_PLUS" and not override_reason.strip():
                validation_error = config["rubric"]["recommendation"].get("plus_grades", {}).get("A_PLUS", {}).get(
                    "prompt", "Registre a justificativa para confirmar A+."
                )
            else:
                _save_rubric_record(record, config, answers, final_grade=final_grade, override_reason=override_reason, status="confirmed")

                avaliacao = Avaliacao2.objects.filter(
                    projeto=projeto,
                    exame=exame,
                    avaliador=request.user,
                    alocacao=banca.alocacao,
                    objetivo=objetivo,
                ).order_by("-momento").first()
                if not avaliacao:
                    avaliacao = Avaliacao2(
                        projeto=projeto,
                        exame=exame,
                        avaliador=request.user,
                        alocacao=banca.alocacao,
                        objetivo=objetivo,
                        primeiro_momento=timezone.now(),
                    )
                final_label = _scale_grade_label(config, final_grade)
                avaliacao.na = False
                avaliacao.nota = converte_conceito(final_label)
                try:
                    avaliacao.peso = pesos.get(objetivo=objetivo).peso
                except Peso.DoesNotExist:
                    avaliacao.peso = 0.0
                avaliacao.momento = timezone.now()
                avaliacao.save()

                return redirect("{0}?avaliador={1}".format(reverse("banca_avaliar", kwargs={"slug": slug}), request.user.id))

    if request.method == "GET" and request.GET.get("node") is None and answers:
        completed_path = calculate_path(config, answers)
        if completed_path:
            tail_node = nodes.get(completed_path[-1], {})
            if tail_node.get("type") == "review":
                return redirect("{0}?avaliador={1}".format(
                    reverse("banca_avaliar", kwargs={"slug": slug}), request.user.id
                ))

    if request.GET.get("intro") == "1" or (
        request.method == "GET" and not answers and request.GET.get("node") is None
    ):
        mode = "intro"
        current_node = None
        path = calculate_path(config, answers)
    else:
        path = calculate_path(config, answers)
        requested_node = request.GET.get("node")
        current_node = nodes.get(requested_node) if requested_node in path else nodes[path[-1]]
        if single_page_sliders and current_node.get("type") != "review":
            mode = "questionnaire"
        elif current_node.get("type") == "review":
            mode = "review" if conditional_boolean or request.GET.get("review") == "full" else "summary"
        else:
            mode = "card"

    recommendation = calculate_rubric_recommendation(config, answers)
    answer_details = collect_answer_details(config, answers)
    selected_answers = answers.get(current_node["id"], []) if current_node else []
    maximum_grade = calculate_maximum_grade(config, answers) if conditional_boolean else None
    allowed_grade_ids = _allowed_grade_ids(config, maximum_grade) if maximum_grade else []
    selected_final_grade = record.final_grade if record.final_grade in allowed_grade_ids or not conditional_boolean else ""
    if not selected_final_grade and not conditional_boolean:
        selected_final_grade = recommendation["recommendedGrade"]
    if validation_error and request.method == "POST" and request.POST.get("final_grade"):
        selected_final_grade = request.POST.get("final_grade")
    completed_dimensions = []
    for detail in answer_details:
        dimension = detail["node"].get("dimension")
        if dimension and dimension not in completed_dimensions:
            completed_dimensions.append(dimension)

    for node in question_nodes:
        node["selected_answer"] = (answers.get(node["id"]) or [""])[0]
        node["slider_step"] = 4 if node.get("boolean") else 1

    context = {
        "titulo": {"pt": config["rubric"].get("title"), "en": config["rubric"].get("title")},
        "mode": mode,
        "banca": banca,
        "projeto": projeto,
        "composicao": composicao,
        "objetivo": objetivo,
        "rubric": config["rubric"],
        "rubric_slug": rubric_id_to_slug(config["rubric"]["id"]),
        "current_node": current_node,
        "question_nodes": question_nodes,
        "selected_answers": selected_answers,
        "path": path,
        "answers": answers,
        "answer_details": answer_details,
        "completed_dimensions": completed_dimensions,
        "recommendation": recommendation,
        "maximum_grade": maximum_grade,
        "maximum_grade_label": _scale_grade_label(config, maximum_grade) if maximum_grade else "",
        "allowed_grade_ids": allowed_grade_ids,
        "conditional_boolean": conditional_boolean,
        "final_grade": selected_final_grade,
        "override_reason": record.override_reason,
        "validation_error": validation_error,
        "review_actions": config["rubric"].get("review", {}).get("actions", []),
    }
    return render(request, "professores/rubrica_evidencias.html", context=context)


@transaction.atomic
def banca_avaliar(request, slug, documento_id=None):
    """Cria uma tela para preencher avaliações de bancas."""
    configuracao = get_object_or_404(Configuracao)
    mensagem = ""

    try:
        banca = Banca.objects.get(slug=slug)
        if banca.projeto is None and banca.alocacao is None:
            return HttpResponseNotFound("<h1>Banca não registrada corretamente!</h1>")
        
        adm = PFEUser.objects.filter(pk=request.user.pk, tipo_de_usuario=4).exists()  # se adm
        vencida = banca.endDate.date() + datetime.timedelta(days=configuracao.prazo_avaliar_banca) < datetime.date.today()

        if vencida:  # prazo vencido
            mensagem += render_message("Banca Vencida", {"banca": banca, "configuracao": configuracao})
            if not adm:  # se administrador passa direto
                context = {
                    "area_principal": True,
                    "mensagem": {"pt": mensagem, "en": mensagem},  # Arrumar isso
                }
                return render(request, "generic_ml.html", context=context)

    except Banca.DoesNotExist:
        return HttpResponseNotFound("<h1>Banca não encontrada!</h1>")

    projeto = banca.get_projeto()

    # Usado para pegar o relatório de avaliação de banca para usuários não cadastrados
    if documento_id:
        try:
            documento = Documento.objects.get(id=documento_id, projeto=projeto)
        except Documento.DoesNotExist:
            mensagem = {
                "pt": "<b>Documento não encontrado!</b><br><small>Verifique se o link está correto ou se o documento ainda está disponível para visualização.</small>",
                "en": "<b>Document not found!</b><br><small> Please check if the link is correct or if the document is still available for viewing.</small>",
            }
            context = {
                "area_principal": True,
                "mensagem": mensagem,
            }
            return render(request, "generic_ml.html", context=context)
        path = str(documento.documento).split('/')[-1]
        local_path = os.path.join(settings.MEDIA_ROOT, "{0}".format(documento.documento))
        diferenca = (datetime.date.today() - banca.endDate.date()).days
        if diferenca > 2 * configuracao.prazo_avaliar_banca:
            mensagem = {
                "pt": "<h3><b>Link expirado!</b><br> Documentos só podem ser visualizados até " + str(2 * configuracao.prazo_avaliar_banca) + " dias após a data da banca!</h3>",
                "en": "<h3><b>Expired link!</b><br> Documents can only be viewed up to " + str(2 * configuracao.prazo_avaliar_banca) + " days after the date of the examination board!</h3>",
            }
            context = {
                "area_principal": True,
                "mensagem": mensagem,
            }
            return render(request, "generic_ml.html", context=context)
        return le_arquivo(request, local_path, path, bypass_confidencial=True)

    exame = get_object_or_404(Exame, sigla=banca.sigla)
    composicao = Composicao.objects.filter(exame=exame, data_inicial__lte=banca.startDate).order_by("-data_inicial").first()
    objetivos = composicao.pesos.all()
    pesos = Peso.objects.filter(composicao=composicao)

    alocacoes = []
    if banca.sigla in ["BI", "BF"]: 
        alocacoes = Alocacao.objects.filter(projeto=projeto)

    exame_individual = None
    objetivos_individuais = []
    pesos_individuais = None
    if banca.sigla == "BI":
        exame_individual = get_object_or_404(Exame, sigla="BII")
        composicao_individual = Composicao.objects.filter(exame=exame_individual, data_inicial__lte=banca.startDate).order_by("-data_inicial").first()
        if composicao_individual:
            objetivos_individuais = composicao_individual.pesos.all()
            pesos_individuais = Peso.objects.filter(composicao=composicao_individual)
    elif banca.sigla == "BF":
        exame_individual = get_object_or_404(Exame, sigla="BFI")
        composicao_individual = Composicao.objects.filter(exame=exame_individual, data_inicial__lte=banca.startDate).order_by("-data_inicial").first()
        if composicao_individual:
            objetivos_individuais = composicao_individual.pesos.all()
            pesos_individuais = Peso.objects.filter(composicao=composicao_individual)
    
    if request.method == "POST":
        if "avaliador" in request.POST:

            # Serializa reenvios concorrentes da mesma banca antes de arquivar e recriar notas.
            Projeto.objects.select_for_update().get(pk=projeto.pk)
            avaliador = get_object_or_404(PFEUser, pk=int(request.POST["avaliador"]))
            # Identifica que uma avaliação/observação já foi realizada anteriormente
            avaliacoes_anteriores = Avaliacao2.objects.filter(projeto=projeto, avaliador=avaliador, exame=exame)
            observacoes_anteriores = Observacao.objects.filter(projeto=projeto, avaliador=avaliador, exame=exame)
            if banca.alocacao:
                avaliacoes_anteriores = avaliacoes_anteriores.filter(alocacao=banca.alocacao)
                observacoes_anteriores = observacoes_anteriores.filter(alocacao=banca.alocacao)
            
            realizada = avaliacoes_anteriores.exists()

            # Mover avaliação anterior para base de dados de Avaliações Velhas
            move_avaliacoes(avaliacoes_anteriores, observacoes_anteriores)

            objetivos_possiveis = len(objetivos)
            julgamento = [None]*objetivos_possiveis
            
            avaliacoes = dict(filter(lambda elem: elem[0][:9] == "objetivo.", request.POST.items()))
            for i, aval in enumerate(avaliacoes):

                pk_objetivo, conceito = request.POST[aval].split('.')
                objetivo_avaliado = get_object_or_404(ObjetivosDeAprendizagem, pk=pk_objetivo)
                julgamento[i] = Avaliacao2.objects.create(projeto=projeto, exame=exame, avaliador=avaliador)
                julgamento[i].alocacao = banca.alocacao  # Caso Probation
                julgamento[i].objetivo = objetivo_avaliado

                if conceito == "NA":
                    julgamento[i].na = True
                else:
                    julgamento[i].na = False
                    julgamento[i].nota = converte_conceito(conceito)
                    if exame.titulo == "Banca Intermediária" or exame.titulo == "Banca Final":
                        julgamento[i].peso = pesos.get(objetivo=julgamento[i].objetivo).peso
                    else:
                        julgamento[i].peso = 0.0 

                julgamento[i].save()

            julgamento_observacoes = None
            if ("observacoes_orientador" in request.POST and request.POST["observacoes_orientador"] != "") or \
               ("observacoes_estudantes" in request.POST and request.POST["observacoes_estudantes"] != "") or \
               ("destaque" in request.POST) or \
               ("entender" in request.POST) or ("idear" in request.POST) or ("prototipar" in request.POST) or \
               ("testar" in request.POST) or ("implementar" in request.POST):
                julgamento_observacoes = Observacao.objects.create(projeto=projeto, exame=exame, avaliador=avaliador)
                julgamento_observacoes.alocacao = banca.alocacao  # Caso Probation
                julgamento_observacoes.observacoes_orientador = request.POST.get("observacoes_orientador")
                julgamento_observacoes.observacoes_estudantes = request.POST.get("observacoes_estudantes")                
                julgamento_observacoes.destaque = True if request.POST.get("destaque") == "true" else False
                julgamento_observacoes.entender = int(request.POST.get("entender", 0))
                julgamento_observacoes.idear = int(request.POST.get("idear", 0))
                julgamento_observacoes.prototipar = int(request.POST.get("prototipar", 0))
                julgamento_observacoes.testar = int(request.POST.get("testar", 0))
                julgamento_observacoes.implementar = int(request.POST.get("implementar", 0))
                julgamento_observacoes.save()

            if "arquivo" in request.FILES:
                if exame.sigla == "BI":
                    doc__sigla="RAMBI"
                else:  #elif exame.sigla == "BF":
                    doc__sigla="RAMBF"
                # Envia documento com anotações para os envolvidos intantanemente
                documento = cria_material_documento(request, "arquivo", sigla=doc__sigla, confidencial=True,
                                                    projeto=projeto, usuario=avaliador,
                                                    prefix="rev_"+str(avaliador.first_name)+"_"+str(exame.sigla)+"_")
                if documento:
                    documento.anotacao = exame.titulo
                    documento.save()
                    subject = "Capstone | Documento com anotações - " + exame.titulo + " "
                    subject += projeto.get_titulo_org()
                    doc_url = request.scheme + "://" + request.get_host() + documento.documento.url
                    data_envio = datetime.datetime.now().strftime("%d/%m/%Y %H:%M")

                    mensagem_anot = f"""
                    <div style='font-family: Arial, sans-serif; color:#1f2937; line-height:1.5;'>
                        <div style='font-size:16px; font-weight:700; color:#0f172a; margin-bottom:10px;'>
                            Anotações em Relatório de Banca Capstone
                        </div>

                        <div style='border:1px solid #e2e8f0; border-radius:8px; background:#f8fafc; padding:12px 14px;'>
                            <div><strong>Anotações realizadas por:</strong> {avaliador.get_full_name()}</div>
                            <div><strong>Banca:</strong> {exame.titulo}</div>
                            <div><strong>Projeto:</strong> {projeto.get_titulo_org()}</div>
                            <div><strong>Data:</strong> {data_envio}</div>
                        </div>

                        <div style='margin-top:14px; border:2px solid #f59e0b; border-radius:10px; background:#fffbeb; padding:12px 14px;'>
                            <div style='font-size:13px; font-weight:700; color:#92400e; margin-bottom:4px;'>
                                Importante: revise este documento com atenção
                            </div>
                            <div style='font-size:13px; color:#78350f; margin-bottom:10px;'>
                                Este relatório revisado contém anotações relevantes da banca para orientar ajustes do projeto e no relatório.
                            </div>
                            &#128196; 
                            <a href='{doc_url}' target='_blank' rel='noopener noreferrer' style='color:#b45309; font-weight:700; font-size:13px;'>
                                {doc_url}
                            </a>
                        </div>
                    </div>
                    """
                    
                    recipient_list = [alocacao.aluno.user.email for alocacao in projeto.alocacao_set.all()]
                    recipient_list.append(avaliador.email)
                    recipient_list.append(projeto.orientador.user.email)
                    email(subject, recipient_list, mensagem_anot)


            # Julgmamentos individuais para estudantes em Bancas Intermediárias e Finais
            julgamentos_individuais = {}
            if banca.sigla in ["BI", "BF"]:  # Intermediária e Final
                
                avaliacoes_individuais = dict(filter(lambda elem: elem[0][:12] == "bindividual.", request.POST.items()))
                objetivos_individuais_possiveis = len(objetivos_individuais) 

                for alocacao in alocacoes:
                    julgamentos_individuais[alocacao] = [None]*objetivos_individuais_possiveis
                    idx_alocacao = 0
                    for aval in avaliacoes_individuais:
                        prefix = "bindividual.{0}.".format(alocacao.id)
                        if aval.startswith(prefix):
                            if idx_alocacao >= objetivos_individuais_possiveis:
                                continue
                            pk_objetivo, conceito = request.POST[aval].split('.')
                            objetivo_individual = get_object_or_404(ObjetivosDeAprendizagem, pk=pk_objetivo)
                            avaliacoes_anteriores_individuais = Avaliacao2.objects.filter(
                                projeto=projeto, exame=exame_individual, avaliador=avaliador,
                                alocacao=alocacao, objetivo=objetivo_individual,
                            )
                            move_avaliacoes(avaliacoes_anteriores_individuais)
                            julgamentos_individuais[alocacao][idx_alocacao] = Avaliacao2.objects.create(projeto=projeto, exame=exame_individual, avaliador=avaliador)
                            julgamentos_individuais[alocacao][idx_alocacao].alocacao = alocacao
                            julgamentos_individuais[alocacao][idx_alocacao].objetivo = objetivo_individual

                            if conceito == "NA":
                                julgamentos_individuais[alocacao][idx_alocacao].na = True
                            else:
                                julgamentos_individuais[alocacao][idx_alocacao].na = False
                                julgamentos_individuais[alocacao][idx_alocacao].nota = converte_conceito(conceito)
                                if exame_individual.titulo == "Banca Intermediária Individual" or exame_individual.titulo == "Banca Final Individual":
                                    julgamentos_individuais[alocacao][idx_alocacao].peso = pesos_individuais.get(objetivo=julgamentos_individuais[alocacao][idx_alocacao].objetivo).peso
                                else:
                                    julgamentos_individuais[alocacao][idx_alocacao].peso = 0.0 

                            julgamentos_individuais[alocacao][idx_alocacao].save()
                            idx_alocacao += 1



            subject = "Capstone | Avaliação de Banca - " + exame.titulo + " "
            if exame.sigla == "P":
                subject += banca.alocacao.aluno.user.get_full_name() + " "
            subject += projeto.get_titulo_org()

            # Envio de mensagem para Avaliador
            context_carta = {
                "request": request,
                "avaliador": avaliador,
                "realizada": realizada,
                "banca": banca,
                "periodo_para_rubricas": exame.periodo_para_rubricas,
                "julgamento": julgamento,
                "julgamento_observacoes": julgamento_observacoes,
                "julgamentos_individuais": julgamentos_individuais,
                "destaque": True if request.POST.get("destaque") == "true" else False,
            }
            message = render_message("Resultado Avaliador", context_carta, urlize=False)

            recipient_list = [avaliador.email, ]
            email(subject, recipient_list, message)
            
            # Envio de mensagem para Orientador / Coordenação
            message = mensagem_orientador(banca)
            
            if exame.sigla in ["BI", "BF"]:  # Intermediária e Final
                recipient_list = [projeto.orientador.user.email, ]
            else:  # Falconi ou Probation
                recipient_list = [configuracao.coordenacao.user.email, ]
            email(subject, recipient_list, message)

            resposta = {"pt": "Avaliação submetida e enviada para:<br>", "en": "Evaluation submitted and sent to:<br>"}
            for recipient in recipient_list:
                resposta["pt"] += "&bull; {0}<br>".format(recipient)
                resposta["en"] += "&bull; {0}<br>".format(recipient)
            if realizada:
                resposta["pt"] += "<br><br><h2>Essa é uma atualização de uma avaliação já enviada anteriormente!</h2><br><br>"
                resposta["en"] += "<br><br><h2>This is an update of an evaluation already sent!</h2><br><br>"

            context = {
                "area_principal": True,
                "mensagem": resposta,
            }
            return render(request, "generic_ml.html", context=context)

        return HttpResponse("Avaliação não submetida.")
    else:

        pessoas, membros = coleta_membros_banca(banca)

        # Identificando quem seria o avaliador
        avaliador_id = request.GET.get("avaliador")
        if avaliador_id:
            try:
                avaliador_id = int(avaliador_id)
            except ValueError:
                return HttpResponseNotFound("<h1>Usuário não encontrado!</h1>")
        else:
            avaliador_id = request.user.pk if request.user.is_authenticated else None
        
        conceitos = [None]*len(objetivos)
        for i in range(len(objetivos)):
            try:
                tmp_objetivo = int(request.GET.get("objetivo"+str(i), '0'))
            except ValueError:
                return HttpResponseNotFound("<h1>Erro em objetivo!</h1>")
            tmp_conceito = request.GET.get("conceito"+str(i), '')
            conceitos[i] = (tmp_objetivo, tmp_conceito)

        map_tipo_documento = {
            "BF": TipoDocumento.objects.filter(nome__in=["Apresentação da Banca Final", "Relatório Final de Grupo", "Relatório Final Individual"]),
            "BI": TipoDocumento.objects.filter(nome__in=["Apresentação da Banca Intermediária", "Relatório Intermediário de Grupo", "Relatório Intermediário Individual"]),
            "F": TipoDocumento.objects.filter(nome__in=["Apresentação da Banca Final", "Relatório Final de Grupo"]),
            "P": TipoDocumento.objects.filter(nome__in=["Parecer para Probation", "Apresentação da Banca Final", "Relatório Final de Grupo"]),
        }

        tipo_documento = map_tipo_documento.get(exame.sigla)

        evento = Evento.get_evento(tipo=composicao.tipo_evento, ano=projeto.ano, semestre=projeto.semestre)


        documentos = None
        if tipo_documento:
            documentos = Documento.objects.filter(tipo_documento__in=tipo_documento, projeto=projeto).order_by("tipo_documento", "-data")

        if exame.sigla == "P":  # Probation
            documentos = documentos | Documento.objects.filter(tipo_documento__sigla="RII", usuario=banca.alocacao.aluno.user) | Documento.objects.filter(tipo_documento__sigla="RIF", usuario=banca.alocacao.aluno.user)
            
        niveis_objetivos = Estrutura.loads(nome="Níveis de Objetivos")

        destaque = request.GET.get("destaque", None)
        if destaque is not None:
            destaque = True if destaque == "True" else False

        _, sem_documentos = bloqueia_avaliacao(documentos, evento)

        atrasado_g = False
        if exame.sigla == "BI":
            documento_grupo = Documento.objects.filter(tipo_documento__nome="Relatório Intermediário de Grupo", projeto=projeto).order_by("data").last()
            if not documento_grupo or documento_grupo.atrasado():
                atrasado_g = True
                if documento_grupo and documento_grupo.atraso_tolerado:
                    atrasado_g = False
        elif exame.sigla == "BF":
            documento_grupo = Documento.objects.filter(tipo_documento__nome="Relatório Final de Grupo", projeto=projeto).order_by("data").last()
            if not documento_grupo or documento_grupo.atrasado():
                atrasado_g = True
                if documento_grupo and documento_grupo.atraso_tolerado:
                    atrasado_g = False

        atrasado_i = {}
        for alocacao in alocacoes:
            if exame.sigla == "BI":
                documento_individual = Documento.objects.filter(tipo_documento__nome="Relatório Intermediário Individual", projeto=projeto, usuario=alocacao.aluno.user).order_by("data").last()
                if not documento_individual or documento_individual.atrasado():
                    atrasado_i[alocacao.id] = True
                    if documento_individual and documento_individual.atraso_tolerado:
                        atrasado_i[alocacao.id] = False
                else:
                    atrasado_i[alocacao.id] = False
            elif exame.sigla == "BF":
                documento_individual = Documento.objects.filter(tipo_documento__nome="Relatório Final Individual", projeto=projeto, usuario=alocacao.aluno.user).order_by("data").last()
                if not documento_individual or documento_individual.atrasado():
                    atrasado_i[alocacao.id] = True
                    if documento_individual and documento_individual.atraso_tolerado:
                        atrasado_i[alocacao.id] = False
                else:
                    atrasado_i[alocacao.id] = False

        entender = request.GET.get("entender", None)
        idear = request.GET.get("idear", None)
        prototipar = request.GET.get("prototipar", None)
        testar = request.GET.get("testar", None)
        implementar = request.GET.get("implementar", None)

        base_url = reverse("banca_avaliar", kwargs={"slug": slug})
        endpoints = [
            {"path": f"{base_url}?avaliador={{valor}}", "method": "GET", "description": "Seleciona o avaliador."},
            {"path": f"{base_url}?objetivo{{num}}={{id}}&conceito{{num}}={{conceito}}", "method": "GET", "description": "Preenche um conceito para um objetivo."},
            {"path": f"{base_url}?observacoes_orientador={{texto}}", "method": "GET", "description": "Preenche as observações do orientador."},
            {"path": f"{base_url}?observacoes_estudantes={{texto}}", "method": "GET", "description": "Preenche as observações dos estudantes."},
            {"path": f"{base_url}?destaque={{valor}}", "method": "GET", "description": "Marca que o avaliador quer destacar o projeto."},
            {"path": f"{base_url}/{{slug}}/{{documento_id}}", "method": "GET", "description": "Baixa o documento de avaliação da banca."},
            {"path": f"{base_url}?entender={{valor}}", "method": "GET", "description": "Preenche o nível de 'Entender'."},
            {"path": f"{base_url}?idear={{valor}}", "method": "GET", "description": "Preenche o nível de 'Idear'."},
            {"path": f"{base_url}?prototipar={{valor}}", "method": "GET", "description": "Preenche o nível de 'Prototipar'."},
            {"path": f"{base_url}?testar={{valor}}", "method": "GET", "description": "Preenche o nível de 'Testar'."},
            {"path": f"{base_url}?implementar={{valor}}", "method": "GET", "description": "Preenche o nível de 'Implementar'."},
        ]

        if request.user.is_authenticated and not request.user.is_anonymous and request.GET.get("sem_indicacoes_wizard") != "1":
            rubric_allowed_grades = _rubric_allowed_grades(banca, projeto, exame, request.user, pesos)
        else:
            rubric_allowed_grades = {} 

        context = {
            "titulo": {"pt": "Formulário de Avaliação de Bancas", "en": "Examination Board Evaluation Form"},
            "projeto": projeto,
            "estudante": banca.alocacao.aluno if banca.alocacao else None,
            "alocacoes": alocacoes,
            "individual": True if banca.alocacao else False,
            "pessoas": pessoas,
            "membros": membros,
            "pesos": pesos,
            "pesos_individuais": pesos_individuais,
            "banca": banca,
            "composicao": composicao,
            "avaliador": avaliador_id,
            "conceitos": conceitos,
            "documentos": documentos,
            "observacoes_orientador": unquote(request.GET.get("observacoes_orientador", '')),
            "observacoes_estudantes": unquote(request.GET.get("observacoes_estudantes", '')),
            "today": datetime.datetime.now(),
            "periodo_para_rubricas": exame.periodo_para_rubricas,
            "niveis_objetivos": niveis_objetivos,
            "destaque": destaque,
            "endpoints": json.dumps(endpoints),
            "entender": entender,
            "idear": idear,
            "prototipar": prototipar,
            "testar": testar,
            "implementar": implementar,
            "evento": evento,
            "atrasado_g": atrasado_g,  # Só grupo
            "atrasado_i": atrasado_i,  # Por alocação
            "sem_documentos": sem_documentos,
            "rubric_allowed_grades": rubric_allowed_grades,
        }

        if mensagem:
            context["mensagem_aviso"] = {"pt": mensagem, "en": mensagem}

        return render(request, "professores/banca_avaliar.html", context=context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def banca_ver(request, primarykey):
    """Retorna banca pedida."""
    banca = get_object_or_404(Banca, id=primarykey)


    if banca.sigla == "BI":  # (1, "intermediaria"),
        tipo_documento = TipoDocumento.objects.filter(nome="Apresentação da Banca Intermediária") | TipoDocumento.objects.filter(nome="Relatório Intermediário de Grupo")
    elif banca.sigla == "BF":  # (0, "final"),
        tipo_documento = TipoDocumento.objects.filter(nome="Apresentação da Banca Final") | TipoDocumento.objects.filter(nome="Relatório Final de Grupo")
    elif banca.sigla == "F":  # (2, "falconi"),
        # Repetindo banca final para falconi
        tipo_documento = TipoDocumento.objects.filter(nome="Apresentação da Banca Final") | TipoDocumento.objects.filter(nome="Relatório Final de Grupo")
    elif banca.sigla == "P":  # (3, "probation"),
        # Repetindo banca final para probation
        tipo_documento = TipoDocumento.objects.filter(nome="Relatório para Probation") | TipoDocumento.objects.filter(nome="Apresentação da Banca Final") | TipoDocumento.objects.filter(nome="Relatório Final de Grupo")
    else:
        tipo_documento = TipoDocumento.objects.none()

    documentos = Documento.objects.filter(tipo_documento__in=tipo_documento, projeto=banca.projeto)
    if banca.alocacao and banca.alocacao.projeto:
        documentos = documentos | Documento.objects.filter(tipo_documento__in=tipo_documento, projeto=banca.alocacao.projeto)
    documentos = documentos.order_by("tipo_documento", "-data")

    context = {
        "titulo": {"pt": "Banca", "en": "Examination Board"},
        "banca": banca,
        "documentos": documentos,
    }

    return render(request, "professores/banca_ver.html", context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def bancas_alocadas(request):
    """Mostra detalhes sobre o professor."""
    
    bancas = Banca.get_bancas_com_membro(request.user)

    # Usado para inverter as datas das bancas atuais
    periodo = timezone.now().date() - datetime.timedelta(days=30)
    bancas = bancas.annotate(
        custom_order=Case(
            When(startDate__lt=periodo, then=Value(100000000000)),
            When(startDate__gte=periodo, then=Func(F("startDate"), function='EXTRACT', template="%(function)s(EPOCH FROM %(expressions)s)", output_field=FloatField())),
            output_field=FloatField(),
        )
    ).order_by("custom_order", "-startDate")

    context = {
        "titulo": {"pt": "Participação em Bancas", "en": "Member in Examination Boards"},
        "bancas": bancas,
        }
    return render(request, "professores/bancas_alocadas.html", context=context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def bancas_tabela_alocacao_completa(request):
    """Lista todas as bancas agendadas, conforme periodo pedido."""
    configuracao = get_object_or_404(Configuracao)

    membros_pfe = []
    periodo = []

    ano = 2018
    semestre = 2
    while True:
        membros = dict()
        bancas = Banca.objects.all().filter(projeto__ano=ano).filter(projeto__semestre=semestre)
        for banca in bancas:
            for membro in banca.membros():
                membros.setdefault(membro, []).append(banca)

        membros_pfe.append(membros)
        periodo.append(str(ano)+"."+str(semestre))

        if ((ano == configuracao.ano) and (semestre == configuracao.semestre)):
            break

        if semestre == 2:
            semestre = 1
            ano += 1
        else:
            semestre = 2

    # inverti lista deixando os mais novos primeiro
    anos = zip(membros_pfe[::-1], periodo[::-1])

    informacoes = [
        ("#MembrosTable tr > *:nth-child(2)", "e-mail", "e-mail"),
        ("#MembrosTable tr > *:nth-child(3)", "Quantidade", "Quantity"),
        ("#MembrosTable tr > *:nth-child(4)", "Projetos", "Projects"),
    ]

    context = {
        "anos": anos,
        "informacoes": informacoes,
        "titulo": { "pt": "Alocação em Bancas", "en": "Examination Board Assignment" },
    }

    return render(request, "professores/bancas_tabela_alocacao_completa.html", context)


def _get_bancas_context(request, banca=None, data=None):
    """Helper function to build common context for bancas views."""
    configuracao = get_object_or_404(Configuracao)
    projetos = Projeto.objects.filter(ano=configuracao.ano, semestre=configuracao.semestre).exclude(orientador=None)
    alocacoes = Alocacao.objects.filter(projeto__ano=configuracao.ano, projeto__semestre=configuracao.semestre)
    alocacoes = alocacoes.order_by("aluno__user__first_name", "aluno__user__last_name")
    
    professores, falconis = coleta_membros_banca()
    eventos = Evento.get_eventos(configuracao=configuracao)

    bancas = {
        "BI":  eventos.filter(tipo_evento__sigla="BI").order_by("startDate"),
        "BF":  eventos.filter(tipo_evento__sigla="BF").order_by("startDate"),
    }

    if request.user.eh_admin:
         bancas["P"] = eventos.filter(tipo_evento__sigla="P").order_by("startDate")
         bancas["F"] = eventos.filter(tipo_evento__sigla="F").order_by("startDate")

    context = {
        "projetos": projetos,
        "alocacoes": alocacoes,
        "professores": professores,
        "falconis": falconis,
        "bancas": bancas,
        "url": request.get_full_path(),
        "root_page_url": request.session.get("root_page_url", '/'),
        "Banca": Banca,
    }

    if banca:
        context["banca"] = banca
    
    hoje = datetime.date.today()
    bancas_agendadas = Banca.objects.filter(startDate__gt=hoje).order_by("startDate")
    context["projetos_agendados"] = list(bancas_agendadas.values_list("projeto", flat=True))

    # Handle date parameter for tipo_banca detection
    if data:
        context["data"] = data[:10]
        datar = datetime.datetime.strptime(context["data"], "%Y-%m-%d").date()
        
        for tipo, bancas_obj in bancas.items():
            if bancas_obj.exists():
                primeiro, ultimo = bancas_obj.first(), bancas_obj.last()
                if primeiro.startDate and ultimo.endDate and primeiro.startDate <= datar <= ultimo.endDate:
                    context["tipob"] = tipo
                    break

    return context


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def bancas_criar(request, data=None):
    """Cria uma banca de avaliação para o projeto."""
    if request.headers.get("X-Requested-With") == "XMLHttpRequest" and request.method == "POST":
        mensagem, banca, _ = editar_banca(None, request)
        atualizado = mensagem is None
        error = None
        if atualizado:
            error = mensagem_edicao_banca(
                banca, enviar=("enviar_mensagem" in request.POST),
                bloquear_interseccao=not request.user.eh_admin, request=request,
                gerar_meet="gerar_meet" in request.POST,
            )
        if isinstance(error, dict):
            error = "Não foi possível enviar o convite. Verifique os registros do servidor."
        return JsonResponse({"atualizado": atualizado, "mensagem": mensagem, "error": error})

    context = _get_bancas_context(request, data=data)
    return render(request, "professores/bancas_view.html", context)



@login_required
@permission_required("users.altera_professor", raise_exception=True)
def agendamento_encontro(request, encontro_id):
    """Cria um agendamento eletrônic de e-mail para uma dinâmica de mentoria."""
    encontro = get_object_or_404(Encontro, pk=encontro_id)
    error = mensagem_convite_encontro( encontro=encontro, enviar=True)
    if error:
        mensagem = {"pt": "Erro ao enviar agendamento de e-mail para mentoria: "+str(error), "en": "Error sending mentorship dynamic e-mail scheduling: "+str(error)}
        return render(request, "generic_ml.html", context={"area_principal": True, "mensagem_erro": mensagem})
    else:
        mensagem = {"pt": "Agendamento de e-mail para mentoria enviado com sucesso!", "en": "Mentorship dynamic e-mail scheduling sent successfully!"}
        return render(request, "generic_ml.html", context={"area_principal": True, "mensagem": mensagem})


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def bancas_editar(request, primarykey=None):
    """Edita uma banca de avaliação para o projeto."""
    if primarykey is None:
        return HttpResponseNotFound("<h1>Erro!</h1>")

    banca = get_object_or_404(Banca, pk=primarykey)

    if request.headers.get("X-Requested-With") == "XMLHttpRequest" and request.method == "POST":
        if ("gerar_meet" in request.POST and not request.user.eh_admin
                and (not banca.projeto or not banca.projeto.orientador
                     or banca.projeto.orientador.user != request.user)):
            return JsonResponse({"atualizado": False, "mensagem": "Você não tem permissão para gerar o link desta banca."}, status=403)
        atualizado = True
        mensagem = ""
        error = None
        excluido = "excluir" in request.POST
        enviar_mensagem = "enviar_mensagem" in request.POST
        atualizacao = []

        if "atualizar" in request.POST:
            mensagem, _, atualizacao = editar_banca(banca, request)
            if mensagem is None:
                error = mensagem_edicao_banca(banca, atualizada=atualizado, enviar=enviar_mensagem, bloquear_interseccao=not request.user.eh_admin, request=request, atualizacao=atualizacao, gerar_meet="gerar_meet" in request.POST)
            else:
                atualizado = False
        elif excluido:
            error = mensagem_edicao_banca(banca, atualizada=atualizado, excluida=True, enviar=enviar_mensagem, bloquear_interseccao=not request.user.eh_admin, request=request)
            if "projeto" in request.POST:
                banca.delete()
        else:
            return HttpResponse("Atualização não realizada.", status=401)

        confirmacao = None
        if atualizado:
            if excluido:
                confirmacao = {"pt": "Banca excluída com sucesso!", "en": "Examination board deleted successfully!"}
            elif enviar_mensagem and not error:
                confirmacao = {"pt": "Banca atualizada e mensagem enviada aos envolvidos!", "en": "Examination board updated and message sent to those involved!"}
            else:
                confirmacao = {"pt": "Banca atualizada com sucesso!", "en": "Examination board updated successfully!"}

        if isinstance(error, dict):
            error = "Não foi possível enviar o convite. Verifique os registros do servidor."
        return JsonResponse({"atualizado": atualizado, "error": error, "mensagem": mensagem, "confirmacao": confirmacao})
    
    context = _get_bancas_context(request, banca=banca)
    return render(request, "professores/bancas_view.html", context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def bancas_tabela_alocacao(request):
    """Lista todas as bancas agendadas, conforme periodo pedido."""
    if request.method == "POST":
        if "edicao" in request.POST:
            edicao = request.POST["edicao"]
            if edicao == "todas":
                bancas = Banca.objects.all()
            else:
                ano, semestre = edicao.split('.')
                if semestre == "1/2":
                    bancas = Banca.objects.filter(projeto__ano=ano)
                else:
                    bancas = Banca.objects.filter(projeto__ano=ano, projeto__semestre=semestre)

            membros = dict()
            
            for banca in bancas:
                for membro in banca.membros():
                    membros.setdefault(membro, []).append(banca)
    
        cabecalhos = [{"pt": "Nome", "en": "Name"},
                      {"pt": "e-mail", "en": "e-mail"},
                      {"pt": "Grupos", "en": "Groups"},
                      {"pt": "Projetos", "en": "Projects"}]
        
        context = {
            "cabecalhos": cabecalhos,
            "membros": membros,
            }

    else:
        context = {
            "titulo": { "pt": "Alocação em Bancas", "en": "Examination Board Allocation" },
            "edicoes": get_edicoes(Projeto, anual=True)[0],
            }

    return render(request, "professores/bancas_tabela_alocacao.html", context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def coorientacoes_alocadas(request):
    """Mostra detalhes sobre o professor."""
    context = {
        "titulo": {"pt": "Projetos Coorientados", "en": "Cooriented Projects"},
        "coorientacoes": Coorientador.objects.filter(usuario=request.user).order_by("-projeto__ano", "-projeto__semestre"),
        }
    return render(request, "professores/coorientacoes_alocadas.html", context=context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def dinamicas_index(request, facilit_id=None):
    """Menus de encontros/mentorias."""

    encontros = Encontro.objects.all().order_by("startDate")
    
    if facilit_id and request.user.eh_admin:  # Administrador
        facilitador = get_object_or_404(PFEUser, pk=facilit_id)
        encontros = encontros.filter(facilitador=facilitador)

    context = {
        "titulo": {"pt": "Agendar Mentorias", "en": "Schedule Mentorships"},
        "encontros": encontros,
        "dias_fundos": Evento.objects.filter(tipo_evento__sigla__in=["FERI",])
    }
    return render(request, "professores/dinamicas_index.html", context)


# @login_required
# @permission_required("users.altera_professor", raise_exception=True)
# É permitido que qualquer professor veja o calendário de bancas, mesmo que não seja admin
def bancas_index(request, prof_id=None):
    """Menus de bancas e calendario de bancas."""
    if prof_id is not None:
        try:
            prof_id = int(prof_id)
        except (TypeError, ValueError):
            raise Http404()
    dias_bancas = Evento.objects.filter(tipo_evento__sigla__in=("BI", "BF", "P", "F", "FERI"))
    if request.user.is_authenticated:
        usuario = request.user
        if prof_id and request.user.eh_admin:  # Administrador
            professor = get_object_or_404(Professor, pk=prof_id)
        elif request.user.eh_prof:
            professor = request.user.professor
        else:
            professor = None
    else:
        usuario = None
        professor = None

    # checando se projetos atuais tem banca marcada
    configuracao = get_object_or_404(Configuracao)
    hoje = datetime.date.today()
    bancas = Banca.objects.filter(startDate__gt=hoje).order_by("startDate")
    sem_banca = Projeto.objects.filter(ano=configuracao.ano, semestre=configuracao.semestre, orientador=professor)
    for banca in bancas:
        if banca.projeto:
            sem_banca = sem_banca.exclude(id=banca.projeto.id)

    # Usando para #atualizar a página raiz no edit da banca
    request.session["root_page_url"] = request.build_absolute_uri()
    context = {
        "titulo": {"pt": "Agenda de Bancas", "en": "Examination Board Schedule"},
        "dias_bancas": dias_bancas,
        "view": request.GET.get("view", None),
        "date": request.GET.get("date", None),
        "usuario": usuario,
        "sem_banca": sem_banca,
        "root_page_url": request.session["root_page_url"],  # Usando para #atualizar a página raiz no edit da banca
    }

    return render(request, "professores/bancas_index.html", context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def dinamicas_lista(request, edicao=None):
    """Mostra os horários de dinâmicas."""

    if request.headers.get("X-Requested-With") == "XMLHttpRequest" and request.method == "POST": # Ajax check
        if "edicao" in request.POST:
            context = puxa_encontros(request.POST["edicao"])

    elif request.method == "POST":
        aviso = ""
        # pega todas as mentorias marcadas
        dados = request.POST.getlist("mentoria")
        for d in dados:
            encontro = get_object_or_404(Encontro, pk=d)
            if not encontro.get_projeto():
                aviso += "Mentoria de encontro: " + encontro.__str__() + " não enviada (sem projeto)<br>"
                continue
            error = mensagem_convite_encontro( encontro=encontro, enviar=True)
            aviso += "Mentoria de projeto: " + encontro.get_projeto().get_titulo_org() + (" não enviada" if error else " enviada") + "<br>"

        mensagem = {
            "pt": "Agendamentos de Mentorias enviadas.<br><br>" + aviso,
            "en": "Mentorship Scheduling sent.<br><br>" + aviso,
        }
        context = {
            "voltar": True,
            "area_principal": True,
            "mensagem": mensagem,
        }
        return render(request, "generic_ml.html", context=context)

    else:  # GET request

        informacoes = [
                (".tematica", "tematica", "theme"),
                (".local", "local", "local"),
                (".grupo", "grupo", "group"),
                (".orientacao", "orientação", "supervision"),
                (".cursos", "cursos", "programs"),
                (".facilitador", "facilitador", "facilitator"),
                (".avaliacao", "link avaliação", "evaluation link"),
                (".agendamento", "agendamento", "schedule"),
                (".email", "e-mail", "e-mail"),
                (".editar", "editar", "edit"),
                (".sem_agendamento", "sem agendamento", "without schedule"),
            ]

        configuracao = get_object_or_404(Configuracao)
        context = {
                "titulo": {"pt": "Listagem das Mentorias", "en": "List of Mentoring"},
                "edicoes": get_edicoes(Projeto)[0],
                "informacoes": informacoes,
                "configuracao": configuracao,
                "tematicas": TematicaEncontro.objects.all().order_by("nome"),
            }
        
        if edicao:
            edicao = edicao.strip()
            if '.' in edicao:
                context["selecionada_edicao"] = edicao
            elif edicao in ("proximas", "todas"):
                pass
            elif edicao.isdigit():
                context["projeto"] = get_object_or_404(Projeto, id=edicao)
            else:
                raise Http404("Edição inválida.")
        
    # Usando para #atualizar a página raiz no edit da banca
    request.session["root_page_url"] = request.build_absolute_uri()
    context["root_page_url"] = request.session["root_page_url"]
    context["configuracao"] = get_object_or_404(Configuracao)
    context["dias_fundos"] = Evento.objects.filter(tipo_evento__sigla__in=["FERI",])

    return render(request, "professores/dinamicas_lista.html", context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def bancas_lista(request, edicao=None):
    """Lista as bancas agendadas, conforme periodo ou projeto pedido."""
    configuracao = get_object_or_404(Configuracao)
    context = {"titulo": {"pt": "Listagem das Bancas", "en": "List of Examination Boards"},}
    
    # Usando para #atualizar a página raiz no edit da banca
    request.session["root_page_url"] = request.build_absolute_uri()
    context["root_page_url"] = request.session["root_page_url"]

    context["dias_bancas"] = Evento.objects.filter(tipo_evento__sigla__in=("BI", "BF", "P", "F", "FERI"))
    context["tipos_bancas"] = Exame.objects.filter(banca=True).order_by("id")
    context["tipo_banca"] = "todos"  # Default value
    context["com_tipo_banca"] = True  # Permite que edicoes_ajax.html colete tipo_banca
        
    if request.headers.get("X-Requested-With") == "XMLHttpRequest" and request.method == "POST":
        tipo_banca = request.POST.get("tipo_banca", "todos")
        context["tipo_banca"] = tipo_banca
        
        if "edicao" in request.POST:
            context.update(puxa_bancas(request.POST["edicao"], tipo_banca))
        else:
            context.update(puxa_bancas("proximas", tipo_banca))
        
    elif request.method == "POST":
        aviso = ""
        # pega todas as bancas marcadas
        dados = request.POST.getlist("banca")
        for d in dados:
            banca = get_object_or_404(Banca, pk=d)
            projeto = banca.get_projeto()
            recipient_list = []
            for membro in banca.membros():
                recipient_list.append(membro.email)
            recipient_list.append(configuracao.coordenacao.user.email)
            if banca and banca.alocacao:
                assunto = "Capstone | Banca: " + banca.alocacao.aluno.user.get_full_name() + " " + banca.alocacao.projeto.get_titulo_org()
            else:
                assunto = "Capstone | Banca: " + projeto.get_titulo_org()
            context_carta = {
                "request": request,
                "projeto": projeto,
                "banca": banca,
            }
            mensagem = render_message("Mensagem Banca", context_carta, urlize=False)
            email(assunto, recipient_list, mensagem)
            aviso += "Banca de " + projeto.get_titulo_org() + " enviada para: " + str(recipient_list) + "<br>"

        mensagem = {
            "pt": "Mensagens de Avaliação de Bancas enviadas.<br><br>" + aviso,
            "en": "Examination Board Evaluation Messages sent.<br><br>" + aviso,
        }
        context = {
            "voltar": True,
            "area_principal": True,
            "mensagem": mensagem,
        }
        return render(request, "generic_ml.html", context=context)

    else:  # GET request
        context["informacoes"] = [
                (".local", "local", "local"),
                (".link", "video-conferência", "video-conference"),
                (".grupo", "grupo", "group"),
                (".orientacao", "orientação", "supervision"),
                (".cursos", "cursos", "programs"),
                (".banca", "avaliadores", "examiners"),
                (".avaliacao", "link avaliação", "evaluation link"),
                (".agendamento", "agendamento", "schedule"),
                (".email", "e-mail", "e-mail"),
                (".editar", "editar", "edit"),
                (".sem_agendamento", "sem agendamento", "without schedule"),
            ]
        context["edicoes"] = get_edicoes(Projeto)[0]

        if edicao:
            edicao = edicao.strip()
            if '.' in edicao:
                context["selecionada_edicao"] = edicao
            elif edicao in ("proximas", "todas"):
                pass
            elif edicao.isdigit():
                context["projeto"] = get_object_or_404(Projeto, id=edicao)
            else:
                raise Http404("Edição inválida.")

    return render(request, "professores/bancas_lista.html", context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def mensagem_email(request, tipo=None, primarykey=None):
    """Envia mensagens."""

    if primarykey is None:
        return HttpResponseNotFound("<h1>Erro!</h1>")

    # Envia mensagem diretamente
    if request.headers.get("X-Requested-With") == "XMLHttpRequest" and request.method == "POST":

        mensagem = ""
        if "assunto" in request.POST and "para" in request.POST and "mensagem" in request.POST:
            assunto = request.POST["assunto"]
            para = request.POST["para"]
            mensagem = request.POST["mensagem"]
        else:
            return HttpResponse("Envio não realizado.", status=401)

        recipient_list = para.split(';')
        configuracao = get_object_or_404(Configuracao)
        recipient_list.append(configuracao.coordenacao.user.email)

        email(assunto, recipient_list, mensagem)

        context = {
                "atualizado": True,
                "mensagem": mensagem,
            }
        return JsonResponse(context)
    
    subject, para, message = prepara_mensagem_email(request, tipo, primarykey)

    context = {
        "assunto": subject,
        "para": para,
        "mensagem": message,
        "url": request.get_full_path(),
    }
    return render(request, "professores/mensagem_email.html", context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def mentorias_alocadas(request):
    """Mostra detalhes sobre o professor."""
    mentorias = Encontro.objects.exclude(endDate__lt=datetime.date.today(), projeto__isnull=True)
    mentorias = mentorias.filter(facilitador=request.user).order_by("-projeto__ano", "-projeto__semestre", "startDate")
    context = {
        "titulo": {"pt": "Mentorias Facilitadas", "en": "Facilitated Mentoring"},
        "mentorias": mentorias,
        }
    return render(request, "professores/mentorias_alocadas.html", context=context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def mentorias_tabela(request):
    """Lista todas as mentorias agendadas, conforme periodo pedido."""
    if request.method == "POST":
        if "edicao" in request.POST:
            edicao = request.POST["edicao"]
            if edicao == "todas":
                mentorias = Encontro.objects.all()
            else:
                ano, semestre = edicao.split('.')
                if semestre == "1/2":
                    mentorias = Encontro.objects.filter(projeto__ano=ano)
                else:
                    mentorias = Encontro.objects.filter(projeto__ano=ano).filter(projeto__semestre=semestre)

            mentores = dict()
            for mentoria in mentorias.filter(projeto__isnull=False):
                mentores.setdefault(mentoria.facilitador, []).append(mentoria)

        cabecalhos = [{"pt": "Nome", "en": "Name"},
                      {"pt": "e-mail", "en": "e-mail"},
                      {"pt": "Grupos", "en": "Groups"},
                      {"pt": "Projetos", "en": "Projects"}]

        context = {
            "cabecalhos": cabecalhos,
            "mentores": mentores,
            }

    else:
        edicoes = get_edicoes(Projeto, anual=True)[0]
        context = {
            "titulo": { "pt": "Alocação em Mentorias", "en": "Mentoring Allocation" },
            "edicoes": edicoes,
            }

    return render(request, "professores/mentorias_tabela.html", context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def orientacoes_alocadas(request):
    """Mostra detalhes sobre o professor."""
    context = {
        "titulo": {"pt": "Projetos Orientados", "en": "Projects Oriented"},
        "projetos": Projeto.objects.filter(orientador=request.user.professor).order_by("-ano", "-semestre"),
        }
    return render(request, "professores/orientacoes_alocadas.html", context=context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
@transaction.atomic
def entrega_avaliar(request, composicao_id, projeto_id, estudante_id=None):
    """Cria uma tela para preencher avaliações de entregas."""
    
    projeto = Projeto.objects.get(pk=projeto_id)
    if request.user != projeto.orientador.user and request.user.tipo_de_usuario != 4:
        return HttpResponseNotFound("<h1>Você não é o orientador desse projeto!</h1>")

    composicao = Composicao.objects.get(pk=composicao_id)

    estudante = None
    if estudante_id:
        estudante = PFEUser.objects.get(pk=estudante_id)
        if estudante.tipo_de_usuario != 1:
            return HttpResponseNotFound("<h1>Pessoa avaliada não é estudante!</h1>")
        alocacao = Alocacao.objects.get(projeto=projeto, aluno=estudante.aluno)

    objetivos = composicao.pesos.all()
    pesos = Peso.objects.filter(composicao=composicao)
    
    editor = (request.user == projeto.orientador.user) or request.user.eh_admin
    
    if request.method == "POST":

        objetivos_possiveis = 0
        
        if objetivos:
            objetivos_possiveis = len(objetivos)
            julgamento = [None]*objetivos_possiveis
            
            avaliacoes = dict(filter(lambda elem: elem[0][:9] == "objetivo.", request.POST.items()))

            nova_avaliacao = True
            for i, aval in enumerate(avaliacoes):

                obj_nota = request.POST[aval]
                conceito = obj_nota.split('.')[1]
                
                pk_objetivo = int(obj_nota.split('.')[0])
                objetivo = get_object_or_404(ObjetivosDeAprendizagem, pk=pk_objetivo)

                if composicao.exame.grupo:
                    avaliacao, nova_avaliacao = Avaliacao2.objects.get_or_create(projeto=projeto, 
                                                                                 exame=composicao.exame, 
                                                                                 objetivo=objetivo,
                                                                                 avaliador=request.user)
                else:
                    if not estudante or not alocacao:
                        return HttpResponseNotFound("<h1>Estudante não encontrado!</h1>")
                    avaliacao, nova_avaliacao = Avaliacao2.objects.get_or_create(projeto=projeto, 
                                                                                 exame=composicao.exame, 
                                                                                 objetivo=objetivo,
                                                                                 avaliador=request.user,
                                                                                 alocacao=alocacao)

                julgamento[i] = avaliacao

                if conceito == "NA":
                    julgamento[i].na = True
                else:
                    julgamento[i].nota = converte_conceito(conceito)
                    julgamento[i].peso = Peso.objects.get(composicao=composicao, objetivo=objetivo).peso
                    julgamento[i].na = False
                
                julgamento[i].momento = datetime.datetime.now()
                julgamento[i].save()

        else:
            julgamento = [None]
            avaliacao, nova_avaliacao = Avaliacao2.objects.get_or_create(projeto=projeto, 
                                                                    exame=composicao.exame, 
                                                                    objetivo=None,
                                                                    avaliador=request.user)
            julgamento[0] = avaliacao

            if "decisao" in request.POST:
                if request.POST["decisao"] == "1":
                    avaliacao.nota = 10
                else:
                    avaliacao.nota = 1  # Zero é um problema pois pode ser confundido com não avaliado
                avaliacao.peso = 0

            avaliacao.momento = datetime.datetime.now()
            avaliacao.save()


        julgamento_observacoes = None
        if ("observacoes_orientador" in request.POST and request.POST["observacoes_orientador"] != "") or \
           ("observacoes_estudantes" in request.POST and request.POST["observacoes_estudantes"] != ""):
            
            if composicao.exame.grupo:
                observacao, _ = Observacao.objects.get_or_create(projeto=projeto,
                                                                        exame=composicao.exame,
                                                                        avaliador=request.user)
            else:
                if not estudante or not alocacao:
                    return HttpResponseNotFound('<h1>Estudante não encontrado!</h1>')
                observacao, _ = Observacao.objects.get_or_create(projeto=projeto,
                                                                        exame=composicao.exame,
                                                                        avaliador=request.user,
                                                                        alocacao=alocacao)

            julgamento_observacoes = observacao
            julgamento_observacoes.observacoes_orientador = request.POST.get("observacoes_orientador")
            julgamento_observacoes.observacoes_estudantes = request.POST.get("observacoes_estudantes")
            julgamento_observacoes.momento = datetime.datetime.now()
            julgamento_observacoes.save()


        if "arquivo" in request.FILES:
            # Envia documento com anotações para os envolvidos instantanemente
            documento = cria_material_documento(request, "arquivo", sigla="RAO", confidencial=True,
                                                projeto=projeto, usuario=request.user,
                                                prefix="rev_"+str(request.user.first_name)+"_"+str(composicao.exame.sigla)+"_")
            if documento:
                documento.anotacao = composicao.exame.titulo
                documento.save()
                subject = "Capstone | Documento com anotações - " + composicao.exame.titulo + " "
                subject += projeto.get_titulo_org()
                mensagem_anot = "Anotações em Relatório<br>\n<br>\n"
                mensagem_anot += "Anotações realizadas por: " + request.user.get_full_name() + "<br>\n"
                mensagem_anot += "Exame: " + composicao.exame.titulo + "<br>\n"
                mensagem_anot += "Projeto: " + projeto.get_titulo_org() + "<br>\n"
                mensagem_anot += "Data: " + str(datetime.datetime.now()) + "<br>\n<br>\n<br>\n"
                mensagem_anot += "Documento com Anotações: "
                mensagem_anot += "<a href='" + request.scheme + "://" + request.get_host() + documento.documento.url + "' target='_blank' rel='noopener noreferrer'>"
                mensagem_anot += request.scheme + "://" + request.get_host() + documento.documento.url + "</a><br>\n<br>\n<br>\n"
                recipient_list = [alocacao.aluno.user.email for alocacao in projeto.alocacao_set.all()]
                recipient_list.append(request.user.email)
                # recipient_list.append(projeto.orientador.user.email)
                # recipient_list.append(configuracao.coordenacao.user.email)
                email(subject, recipient_list, mensagem_anot)


        resposta = {"pt": "Avaliação concluída com sucesso.<br>", 
                   "en": "Evaluation completed successfully.<br>"}

        envia = "envia" in request.POST
        if envia:
            subject = "Capstone | Resultado da Avaliação (" + composicao.exame.titulo + ") " + projeto.get_titulo_org()
            
            # Mensagem preparada para os estudantes
            context_carta = {
                "projeto": projeto,
                "composicao": composicao,
                "julgamento": julgamento,
                "julgamento_observacoes": julgamento_observacoes,
                "objetivos_possiveis": objetivos_possiveis,
                "individual": not composicao.exame.grupo,
            }
            message = render_message("Resultado Estudantes", context_carta)
        
            # O Orientador e o(s) Estudante(s) serão notificados
            recipient_list = [projeto.orientador.user.email,]
            if estudante:
                recipient_list.append(estudante.email)
            else:
                alocacoes = Alocacao.objects.filter(projeto=projeto)
                for alocacao in alocacoes:
                    recipient_list.append(alocacao.aluno.user.email)

            email(subject, recipient_list, message)
            resposta["pt"] += "<br>Enviada mensagem por e-mail notificando estudantes dos conceitos definidos<br>"
            resposta["en"] += "<br>Sent message by e-mail notifying students of the defined concepts<br>"
        
        if request.user.eh_prof_a:
            request.user.professor.email_avaliacao = envia
            request.user.professor.save()
        
        if not nova_avaliacao:
            resposta["pt"] += "<br><br><h2>Essa é uma atualização de uma avaliação já enviada anteriormente!</h2><br><br>"
            resposta["en"] += "<br><br><h2>This is an update of an evaluation already sent before!</h2><br><br>"
        
        context = {
            "area_principal": True,
            "avaliar_entregas": True,
            "mensagem": resposta,
        }
        return render(request, "generic_ml.html", context=context)

    else:  # Não é POST

        if estudante and (not composicao.exame.grupo):
            documentos = Documento.objects.filter(tipo_documento=composicao.tipo_documento, projeto=projeto, usuario=estudante)
        else:
            documentos = Documento.objects.filter(tipo_documento=composicao.tipo_documento, projeto=projeto)

        evento = Evento.get_evento(tipo=composicao.tipo_evento, ano=projeto.ano, semestre=projeto.semestre)

        if composicao.exame.grupo:
            avaliacoes = Avaliacao2.objects.filter(projeto=projeto, 
                                                exame=composicao.exame, 
                                                avaliador=projeto.orientador.user
                                                )
        else:
            if not estudante or not alocacao:
                return HttpResponseNotFound("<h1>Estudante não encontrado!</h1>")
            avaliacoes = Avaliacao2.objects.filter(projeto=projeto, 
                                                exame=composicao.exame, 
                                                avaliador=projeto.orientador.user,
                                                alocacao=alocacao
                                                )

        conceitos = []
        avaliacao = None
        for i in range(len(avaliacoes)):
            if avaliacoes[i].objetivo:
                tmp_objetivo = avaliacoes[i].objetivo.pk
                tmp_conceito = converte_letra(avaliacoes[i].nota, mais="X")
                conceitos.append( (tmp_objetivo, tmp_conceito) )
            else:
                avaliacao = avaliacoes[i].nota

        if composicao.exame.grupo:
            observacao = Observacao.objects.filter(projeto=projeto, exame=composicao.exame,
                                                    avaliador=projeto.orientador.user).last()
        else:
            if not estudante or not alocacao:
                return HttpResponseNotFound("<h1>Estudante não encontrado!</h1>")
            observacao = Observacao.objects.filter(projeto=projeto, exame=composicao.exame,
                                                    avaliador=projeto.orientador.user, alocacao=alocacao).last()

        atrasado, sem_documentos = bloqueia_avaliacao(documentos, evento)

        niveis_objetivos = Estrutura.loads(nome="Níveis de Objetivos")

        relatorio_revisado_orientador = Documento.objects.filter(projeto=projeto, tipo_documento__sigla="RAO").last()

        context = {
            "titulo": {"pt": "Formulário de Avaliação de Entrega", "en": "Delivery Evaluation Form"},
            "projeto": projeto,
            "composicao": composicao,
            "estudante": estudante,
            "documentos": documentos,
            "evento": evento,
            "periodo_para_rubricas": composicao.exame.periodo_para_rubricas,
            "pesos": pesos,
            "today": datetime.datetime.now(),
            "conceitos": conceitos,
            "observacao": observacao,
            "editor": editor,
            "avaliacao": avaliacao,
            "atrasado": atrasado,
            "sem_documentos": sem_documentos,
            "niveis_objetivos": niveis_objetivos,
            "relatorio_revisado_orientador": relatorio_revisado_orientador,
        }
    
        return render(request, "professores/entrega_avaliar.html", context=context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def informe_bancas(request, sigla):
    """Avisa todos os orientadores dos resultados das Bancas Intermediárias."""

    configuracao = get_object_or_404(Configuracao)
    ano = configuracao.ano
    semestre = configuracao.semestre

    bancas = Banca.objects.filter(projeto__ano=ano, projeto__semestre=semestre, tipo_evento__sigla=sigla)
    administracao = request.user.eh_admin

    if administracao and request.method == "POST":

        for banca in bancas:
            # Envio de mensagem para Orientador / Coordenação
            message = mensagem_orientador(banca, geral=True)
            subject = "Capstone | Resultado Geral da Avaliação de Banca: {0}".format(banca.projeto)
            recipient_list = [banca.projeto.orientador.user.email, ]
            email(subject, recipient_list, message)

        resposta = {"pt": "Informe enviado para:<br>", 
                   "en": "Report sent to:<br>"}

        for banca in bancas:
            resposta["pt"] += "&bull; {0} - banca do dia: {1}<br>".format(banca.projeto.orientador, banca.startDate)
            resposta["en"] += "&bull; {0} - board on: {1}<br>".format(banca.projeto.orientador, banca.startDate)

        context = {
            "area_principal": True,
            "mensagem": resposta,
        }

        return render(request, "generic_ml.html", context=context)

    mensagem_aviso = None
    if not administracao:
        mensagem_aviso = {"pt": "Apenas administradores podem enviar o informe!", "en": "Only administrators can send the report!"}
        
    context = {
        "titulo": {"pt": "Informe de Bancas Finais" if sigla=="BF" else "Informe de Bancas Intermediárias",
                   "en": "Final Examination Boards Report" if sigla=="BF" else "Intermediate Examination Boards Report"},
        "bancas": bancas,
        "administracao": administracao,
        "mensagem_aviso": mensagem_aviso,
    }
    return render(request, "professores/informe_bancas.html", context=context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def resultado_bancas(request):
    """Visualiza os resultados das bancas."""

    projeto_id = request.GET.get("projeto", None)
    banca_id = request.GET.get("banca", None)
    if projeto_id:
        try:
            projeto = get_object_or_404(Projeto, pk=projeto_id)
            bancas = Banca.objects.filter(projeto=projeto_id)
        except (ValueError, TypeError):
            return HttpResponseNotFound("<h1>ID de projeto inválido!</h1>")
    elif banca_id:
        try:
            bancas = Banca.objects.filter(pk=banca_id)
            if not bancas.exists():
                return HttpResponseNotFound("<h1>Banca não encontrada!</h1>")
            projeto = bancas.last().get_projeto()
        except (ValueError, TypeError):
            return HttpResponseNotFound("<h1>ID de banca inválido!</h1>")
    else:
        return HttpResponseNotFound("<h1>Bancas não encontradas!</h1>")

    base_url = reverse("resultado_bancas")
    endpoints = [
        {"path": f"{base_url}?projeto={{valor}}", "method": "GET", "description": "Filtra projetos pelo ID do projeto. Exemplo: projeto=1"},
        {"path": f"{base_url}?banca={{valor}}", "method": "GET", "description": "Filtra projetos pelo ID da banca. Exemplo: banca=1"}
    ]

    context = {
        "titulo": {"pt": "Resultado Bancas", "en": "Examination Boards Result"},
        "objetivos": ObjetivosDeAprendizagem.objects.all(),
        "bancas": bancas,
        "projeto": projeto,
        "endpoints": json.dumps(endpoints),
    }
    return render(request, "professores/resultado_bancas.html", context=context)


@login_required
@transaction.atomic
@permission_required("users.altera_professor", raise_exception=True)
def dinamicas_criar(request, data=None):
    """Cria um encontro."""
    configuracao = get_object_or_404(Configuracao)
    
    if request.headers.get("X-Requested-With") == "XMLHttpRequest" and request.method == "POST":

        mensagem = ""
        if "criar" in request.POST:
            gerar_meet = "gerar_meet" in request.POST
            if gerar_meet and request.POST.get("link", "").strip():
                return JsonResponse({"atualizado": False, "mensagem": "Para gerar um Google Meet, apague primeiro o link informado."})
            form = DinamicasForm(request.POST)
            if not form.is_valid():
                return HttpResponse("Erro com dados do formulário: " + str(form.errors), status=400)

            inicio = form.cleaned_data["inicio"]
            fim = form.cleaned_data["fim"]
            vezes = form.cleaned_data.get("vezes") or 1
            intervalo = form.cleaned_data.get("intervalo") or 0
            local = form.cleaned_data.get("local")
            link = form.cleaned_data.get("link")
            tematica = form.cleaned_data.get("tematica")
            projeto = form.cleaned_data.get("projeto")
            facilitador = form.cleaned_data.get("facilitador")

            diferenca = fim - inicio
            current_start = inicio
            current_end = fim
            falhas_meet = []

            for _ in range(vezes):
                encontro = Encontro(startDate=current_start, endDate=current_end)
                
                if tematica:
                    encontro.tematica = tematica
                if local:
                    encontro.location = local
                if link:
                    encontro.link = link
                if projeto:
                    encontro.projeto = projeto
                if facilitador:
                    encontro.facilitador = facilitador
                
                encontro.save()
                meet_ok = not gerar_meet or gerar_meet_encontro(encontro)
                if not meet_ok:
                    falhas_meet.append(str(encontro.id))

                current_start += diferenca + datetime.timedelta(minutes=intervalo)
                current_end += diferenca + datetime.timedelta(minutes=intervalo)

                if "enviar_mensagem" in request.POST and meet_ok:
                    if encontro.projeto:
                        subject = "Capstone | Dinâmica agendada"
                        recipient_list = []
                        if encontro.projeto:
                            alocacoes = Alocacao.objects.filter(projeto=encontro.projeto)
                            for alocacao in alocacoes:
                                recipient_list.append(alocacao.aluno.user.email)
                        message = message_agendamento_dinamica(encontro, False) # Atualizada
                        email(subject, recipient_list, message)

            if vezes > 1:
                mensagem = "Dinâmicas criadas."
            else:
                mensagem = "Dinâmica criada."

        # else Atualização não realizada.

        context = {
            "atualizado": True,
            "mensagem": mensagem,
            "error": (
                "As mentorias foram salvas, mas não foi possível gerar o Meet para os IDs: "
                + ", ".join(falhas_meet) + ". Nenhuma mensagem foi enviada para essas mentorias."
            ) if "criar" in request.POST and falhas_meet else None,
        }
        return JsonResponse(context)

    context = {
        "projetos": Projeto.objects.filter(ano=configuracao.ano, semestre=configuracao.semestre),
        "professores": PFEUser.objects.filter(tipo_de_usuario__in=[2,4]),  # 'professor' ou 'administrador'
        "falconis": PFEUser.objects.filter(parceiro__organizacao__sigla="Falconi"),
        "parceiros": PFEUser.objects.filter(parceiro__isnull=False).exclude(parceiro__organizacao__sigla="Falconi"),
        "url": request.get_full_path(),
        "root_page_url": request.session.get("root_page_url", '/'),
        "Encontro": Encontro,
        "tematicas": TematicaEncontro.objects.all().order_by("nome"),
    }

    if data:
        context["data"] = data

    return render(request, "professores/dinamicas_view.html", context)



@login_required
@transaction.atomic
@permission_required("users.altera_professor", raise_exception=True)
def dinamicas_editar(request, primarykey=None):
    """Edita um encontro."""

    encontro = Encontro.objects.filter(pk=primarykey).first()

    if encontro is None or primarykey is None:
        if "desbloquear" in request.POST:
            #return None # Encontro foi excluído
            context = {
                "atualizado": True,
                "mensagem": "Encontro não encontrado, pode ter sido excluído.",
            }
            return JsonResponse(context)
        else:
            return HttpResponseNotFound('<h1>Erro na busca de encontro!</h1>')

    configuracao = get_object_or_404(Configuracao)

    if request.headers.get("X-Requested-With") == "XMLHttpRequest" and request.method == "POST": # Ajax check
        gerar_meet = "gerar_meet" in request.POST and "atualizar" in request.POST
        if gerar_meet and request.POST.get("link", "").strip():
            return JsonResponse({"atualizado": False, "mensagem": "Para gerar um Google Meet, apague primeiro o link informado."})
        encontro.bloqueado = False  # Desbloqueia o encontro
        encontro.save()

        mensagem = ""
        if "atualizar" in request.POST:
            form = DinamicasForm(request.POST)
            if not form.is_valid():
                return HttpResponse("Erro com dados do formulário: " + str(form.errors), status=400)

            # Guarda valores antigos para notificação de cancelamento
            projeto_antigo = encontro.projeto
            data_antiga = encontro.startDate

            # Atualiza com valores do form
            encontro.startDate = form.cleaned_data["inicio"]
            encontro.endDate = form.cleaned_data["fim"]
            encontro.location = form.cleaned_data.get("local")
            encontro.link = form.cleaned_data.get("link")
            encontro.tematica = form.cleaned_data.get("tematica")
            encontro.projeto = form.cleaned_data.get("projeto")
            encontro.facilitador = form.cleaned_data.get("facilitador")
            encontro.save()
            meet_ok = not gerar_meet or gerar_meet_encontro(encontro)

            # Notifica sobre cancelamento se mudou projeto/facilitador
            if "enviar_mensagem" in request.POST and meet_ok:
                if projeto_antigo and projeto_antigo != encontro.projeto:
                    subject = "Capstone | Dinâmica cancelada"
                    recipient_list = []
                    alocacoes = Alocacao.objects.filter(projeto=projeto_antigo)
                    for alocacao in alocacoes:
                        recipient_list.append(alocacao.aluno.user.email)
                    message = message_agendamento_dinamica(encontro, data_antiga)
                    email(subject, recipient_list, message)

                # Notifica novo agendamento
                if encontro.projeto:
                    subject = "Capstone | Dinâmica agendada"
                    recipient_list = []
                    if encontro.projeto:
                        alocacoes = Alocacao.objects.filter(projeto=encontro.projeto)
                        for alocacao in alocacoes:
                            recipient_list.append(alocacao.aluno.user.email)
                    cancelado = None
                    if data_antiga != encontro.startDate:
                        cancelado = f"dia {data_antiga.strftime('%d/%m/%Y')} das {data_antiga.strftime('%H:%M')} às {encontro.endDate.strftime('%H:%M')}"
                    message = message_agendamento_dinamica(encontro, cancelado)
                    email(subject, recipient_list, message)

            mensagem = "Dinâmica atualizada."

        elif "excluir" in request.POST:
            if "enviar_mensagem" in request.POST and (encontro.projeto or encontro.facilitador):
                subject = "Capstone | Dinâmica cancelada"
                recipient_list = []
                if encontro.projeto:
                    alocacoes = Alocacao.objects.filter(projeto=encontro.projeto)
                    for alocacao in alocacoes:
                        recipient_list.append(alocacao.aluno.user.email)
                # if encontro.facilitador:
                #     recipient_list.append(encontro.facilitador.email)
                #recipient_list.append(str(configuracao.coordenacao.user.email))
                message = message_agendamento_dinamica(encontro, encontro.startDate)
                email(subject, recipient_list, message)
            encontro.delete()
            mensagem = "Mentoria excluída!"

        error = None
        if "atualizar" in request.POST and not meet_ok:
            error = "A mentoria foi salva, mas não foi possível gerar o Google Meet. Nenhuma mensagem foi enviada; edite a mentoria e tente novamente."
        return JsonResponse({"atualizado": True, "mensagem": mensagem, "error": error})
    
    else:  # Não é POST (e GET)
        encontro.bloqueado = True  # Bloqueia para evitar edição concorrente
        encontro.save()

    context = {
        "projetos": Projeto.objects.filter(ano=configuracao.ano, semestre=configuracao.semestre),
        "professores": PFEUser.objects.filter(tipo_de_usuario__in=[2,4]),  # 'professor' ou 'administrador'
        "falconis": PFEUser.objects.filter(parceiro__organizacao__sigla="Falconi"),
        "parceiros": PFEUser.objects.filter(parceiro__isnull=False).exclude(parceiro__organizacao__sigla="Falconi"),
        "encontro": encontro,
        "url": request.get_full_path(),
        "root_page_url": request.session.get("root_page_url", '/'),
        "Encontro": Encontro,
        "tematicas": TematicaEncontro.objects.all().order_by("nome"),
    }
    return render(request, "professores/dinamicas_view.html", context)


@login_required
@transaction.atomic
@permission_required("users.altera_professor", raise_exception=True)
def dinamicas_editar_edicao(request, edicao):
    """Edita vários encontros."""

    if request.headers.get("X-Requested-With") == "XMLHttpRequest" and request.method == "POST": # Ajax check

        if "desbloquear" in request.POST:
            return JsonResponse({"atualizado": True})
        gerar_meet = "gerar_meet" in request.POST
        if gerar_meet and request.POST.get("link", "").strip():
            return JsonResponse({"atualizado": False, "mensagem": "Para gerar um Google Meet, apague primeiro o link informado."})
        tematica_id = request.POST.get("tematica")
        tematica = get_object_or_404(TematicaEncontro, id=tematica_id) if tematica_id else None
        encontros = puxa_encontros(edicao)["encontros"]
        falhas_meet = []
        for encontro in encontros:
            encontro.location = request.POST.get("local", "")
            if not gerar_meet:
                encontro.link = request.POST.get("link", "")
            encontro.tematica = tematica
            facilitador_id = request.POST.get("facilitador")
            if facilitador_id:
                encontro.facilitador = get_object_or_404(PFEUser, id=facilitador_id) if facilitador_id != '0' else None
            encontro.save()
            if gerar_meet and not gerar_meet_encontro(encontro):
                falhas_meet.append(str(encontro.id))

        context = {
            "atualizado": True,
            "error": (
                "As mentorias foram salvas, mas não foi possível gerar o Meet para os IDs: "
                + ", ".join(falhas_meet) + ". Edite essas mentorias e tente novamente."
            ) if falhas_meet else None,
        }
        return JsonResponse(context)
    
    context = {
        "professores": PFEUser.objects.filter(tipo_de_usuario__in=[2,4]),  # 'professor' ou 'administrador'
        "falconis": PFEUser.objects.filter(parceiro__organizacao__sigla="Falconi"),
        "parceiros": PFEUser.objects.filter(parceiro__isnull=False).exclude(parceiro__organizacao__sigla="Falconi"),
        "todas": True,
        "url": request.get_full_path(),
        "root_page_url": request.session.get("root_page_url", '/'),
        "Encontro": Encontro,
        "tematicas": TematicaEncontro.objects.all().order_by("nome"),
    }
    return render(request, "professores/dinamicas_view.html", context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def orientadores_tabela_completa(request):
    """Alocação dos Orientadores por semestre."""
    configuracao = get_object_or_404(Configuracao)
    orientadores = recupera_orientadores_por_semestre(configuracao)

    cabecalhos = [{"pt": "Nome", "en": "Name"},
                  {"pt": "Grupos", "en": "Groups"},]
    
    context = {
        "titulo": {"pt": "Alocação de Orientadores", "en": "Advisor Allocation"},
        "anos": orientadores,
        "cabecalhos": cabecalhos,
        
    }
    return render(request, "professores/orientadores_tabela_completa.html", context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def orientadores_tabela(request):
    """Alocação dos Orientadores por semestre."""
    
    if request.method == "POST":
        if "edicao" in request.POST:
            edicao = request.POST["edicao"]

            professores_pfe = Professor.objects.all().order_by(Lower("user__first_name"),
                                                               Lower("user__last_name"))

            professores = []

            if edicao == "todas":
                professores_pfe = professores_pfe.filter(professor_orientador__isnull=False).distinct()
            else:
                ano, semestre = edicao.split('.')
                if semestre == "1/2":
                    professores_pfe = professores_pfe.filter(professor_orientador__ano=ano).distinct()
                else:
                    professores_pfe = professores_pfe.filter(professor_orientador__ano=ano,
                                                             professor_orientador__semestre=semestre).distinct()

            professores = professores_pfe

            grupos = []

            for professor in professores:

                grupos_pfe = Projeto.objects.filter(orientador=professor)

                if edicao != "todas":
                    if semestre == "1/2":
                        grupos_pfe = grupos_pfe.filter(ano=ano)
                    else:
                        grupos_pfe = grupos_pfe.filter(ano=ano).\
                                                filter(semestre=semestre)


                grupos.append(grupos_pfe)

            orientacoes = zip(professores, grupos)

        cabecalhos = [{"pt": "Nome", "en": "Name"},
                      {"pt": "Tipo", "en": "Type"},
                      {"pt": "e-mail", "en": "e-mail"},
                      {"pt": "Grupos", "en": "Groups"},
                      {"pt": "Projetos", "en": "Projects"}, ]

        context = {
            "orientacoes": orientacoes,
            "cabecalhos": cabecalhos,
        }

    else:
        
        informacoes = [
            (".semestre", "Semestre", "Semester"),
            (".organizacao", "Organização", "Organization"),
            (".titulo_projeto", "Título do Projeto", "Project Title"),
            (".tamanho_grupo", "Tamanho do Grupo", "Group Size"),
        ]

        context = {
            "edicoes": get_edicoes(Projeto, anual=True)[0],
            "titulo": {"pt": "Alocação de Orientadores", "en": "Advisors Allocation"},
            "informacoes": informacoes,
        }

    return render(request, "professores/orientadores_tabela.html", context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def coorientadores_tabela_completa(request):
    """Alocação dos Coorientadores por semestre."""
    configuracao = get_object_or_404(Configuracao)
    coorientadores_ano = recupera_coorientadores_por_semestre(configuracao)

    cabecalhos = [{"pt": "Nome", "en": "Name"},
                  {"pt": "Grupos", "en": "Groups"},]

    context = {
        "titulo": {"pt": "Alocação de Coorientadores", "en": "Co-Advisor Allocation"},
        "coorientadores_ano": coorientadores_ano,
        "cabecalhos": cabecalhos,
        
    }
    return render(request, "professores/coorientadores_tabela_completa.html", context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def coorientadores_tabela(request):
    """Alocação dos Coorientadores por semestre."""
    
    if request.method == "POST":
        if "edicao" in request.POST:
            edicao = request.POST["edicao"]

            professores_pfe = Professor.objects.all().order_by(Lower("user__first_name"),
                                                               Lower("user__last_name"))

            professores = []

            if edicao == "todas":
                professores_pfe = professores_pfe.filter(user__coorientador__isnull=False).distinct()
            else:
                ano, semestre = edicao.split('.')
                if semestre == "1/2":
                    professores_pfe = professores_pfe.filter(user__coorientador__projeto__ano=ano).distinct()
                else:
                    professores_pfe = professores_pfe.filter(user__coorientador__projeto__ano=ano,
                                                             user__coorientador__projeto__semestre=semestre).distinct()

            professores = professores_pfe

            grupos = []

            for professor in professores:

                grupos_pfe = Coorientador.objects.filter(usuario=professor.user)

                if edicao != "todas":
                    if semestre == "1/2":
                        grupos_pfe = grupos_pfe.filter(projeto__ano=ano)
                    else:
                        grupos_pfe = grupos_pfe.filter(projeto__ano=ano).\
                                                filter(projeto__semestre=semestre)

                grupos.append(grupos_pfe)

            orientacoes = zip(professores, grupos)
    
        context = {
            "orientacoes": orientacoes,
            "cabecalhos": [{"pt": "Nome", "en": "Name"},
                           {"pt": "Tipo", "en": "Type"},
                           {"pt": "e-mail", "en": "e-mail"},
                           {"pt": "Grupos", "en": "Groups"},
                           {"pt": "Projetos", "en": "Projects"}, ],
            }

    else:
        informacoes = [
            (".semestre", "Semestre", "Semester"),
            (".organizacao", "Organização", "Organization"),
            (".titulo_projeto", "Título do Projeto", "Project Title"),
            (".tamanho_grupo", "Tamanho do Grupo", "Group Size"),
        ]

        context = {
            "titulo": {"pt": "Alocação de Coorientadores", "en": "Co-Advisor Allocation"},
            "edicoes": get_edicoes(Projeto, anual=True)[0],
            "informacoes": informacoes,
        }

    return render(request, "professores/coorientadores_tabela.html", context)


@login_required
@permission_required("users.view_administrador", raise_exception=True)
def pendencias_professores(request):
    """Mostra pendencias dos professores."""
    configuracao = get_object_or_404(Configuracao)
    orientadores_ids = Projeto.objects.filter(ano=configuracao.ano, semestre=configuracao.semestre).values_list("orientador", flat=True)
    orientadores = Professor.objects.filter(id__in=orientadores_ids)
    
    bancas = Banca.objects.filter(projeto__ano=configuracao.ano, projeto__semestre=configuracao.semestre)
    membros_banca_ids = {membro.id for banca in bancas for membro in banca.membros()}
    membros_banca = Professor.objects.filter(user__id__in=membros_banca_ids)  

    professores = {}
    for professor in orientadores | membros_banca:
        professores[professor] = ver_pendencias_professor(professor.user, configuracao.ano, configuracao.semestre)

    tipos = [
        ("Planos de Orientação", "planos_de_orientacao"),
        ("Relatos Quinzenais", "relatos_quinzenais"),
        ("Avaliar Entregas", "avaliar_entregas"),
        ("Agendar Bancas", "bancas_index"),
        ("Avaliar Bancas", "avaliar_bancas"),
        ("Avaliações de Pares", "avaliacoes_pares"),
    ]

    context = {
        "titulo": {"pt": "Pendências dos Professores", "en": "Professors Pending Tasks"},
        "professores": professores,
        "tipos": tipos,
        "coordenacao": configuracao.coordenacao,
        }
    
    return render(request, "professores/pendencias_professores.html", context=context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def alocacoes_semanais(request, todos=None):
    """Formulários com as alocações semanais dos estudantes nos projetos."""

    if todos is not None and not request.user.eh_admin:  # Administrador
        return HttpResponse("Acesso negado.", status=401)

    if request.method == "POST":

        if "edicao" not in request.POST:
            return HttpResponse("Algum erro não identificado.", status=401)

        projetos = Projeto.objects.all()
        n_todos = True
        if todos == "todos":
            n_todos = False
        elif todos is not None:  # Filtra por professor específico no campo "todos"
            professor = get_object_or_404(Professor, pk=todos)
            projetos = projetos.filter(orientador=professor)
        else:
            projetos = projetos.filter(orientador=request.user.professor)

        edicao = request.POST["edicao"]
        if edicao != "todas":
            ano, semestre = map(int, edicao.split('.'))
            projetos = projetos.filter(ano=ano, semestre=semestre)
        
        horarios_struct = Estrutura.loads(nome="Horarios Semanais")
        stats = calculate_allocation_statistics(projetos, horarios_struct)
        
        context = {
            "administracao": request.user.eh_admin,
            "projetos": projetos,
            "edicao": edicao,
            "n_todos": n_todos,
            "stats_alunos": stats.get("alunos", []),
            "stats_projetos": stats.get("projetos", []),
            "histogram_alunos": stats.get("histogram_alunos", {}),
            "histogram_projetos": stats.get("histogram_projetos", {}),
        }

    else:
        context = {
                "titulo": {"pt": "Alocações Semanais", "en": "Weekly Allocations"},
                "administracao": request.user.eh_admin,
                "edicoes": get_edicoes(Projeto)[0],
            }

    return render(request, "professores/alocacoes_semanais.html", context=context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def relatos_quinzenais(request, todos=None):
    """Formulários com os projetos e relatos a avaliar do professor orientador."""

    if todos is not None and not request.user.eh_admin:  # Administrador
        return HttpResponse("Acesso negado.", status=401)

    if request.method == "POST":

        if "edicao" not in request.POST:
            return HttpResponse("Algum erro não identificado.", status=401)

        projetos = Projeto.objects.all()
        if todos == "todos":
            pass
        elif todos is not None:
            professor = get_object_or_404(Professor, pk=todos)
            projetos = projetos.filter(orientador=professor)
        else:
            projetos = projetos.filter(orientador=request.user.professor)

        edicao = request.POST["edicao"]
        if edicao != "todas":
            ano, semestre = map(int, edicao.split('.'))
            projetos = projetos.filter(ano=ano, semestre=semestre)
        
        alocacoes = []
        for projeto in projetos:
            alocacoes.append(projeto.get_alocacoes(externos=False))  # Só alocações de alunos internos, pois são os que entregam relatos quinzenais
        
        proj_aloc = zip(projetos, alocacoes)

        context = {
            "administracao": True,
            "proj_aloc": proj_aloc,
            "edicao": edicao,
        }

    else:
        edicoes, ano, semestre = get_edicoes(Projeto)
        context = {
                "titulo": {"pt": "Relatos Quinzenais", "en": "Biweekly Reports"},
                "administracao": True,
                "edicoes": edicoes,
                "selecionada_edicao": f"{ano}.{semestre}",
            }

    return render(request, "professores/relatos_quinzenais.html", context=context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
@transaction.atomic
def relato_avaliar(request, projeto_id, evento_id):
    """Cria uma tela para preencher avaliações dos relatos quinzenais."""
    configuracao = get_object_or_404(Configuracao)
    projeto = get_object_or_404(Projeto, pk=projeto_id)
    evento = get_object_or_404(Evento, pk=evento_id)
    
    evento_anterior = Evento.objects.filter(tipo_evento__sigla="RQ", endDate__lt=evento.endDate).order_by("endDate").last()
    
    alocacoes = Alocacao.objects.filter(projeto=projeto, aluno__externo__isnull=True)

    relatos = []
    for alocacao in alocacoes:
        relatos.append(Relato.objects.filter(alocacao=alocacao,
                                    momento__gt=evento_anterior.endDate + datetime.timedelta(days=1),
                                    momento__lte=evento.endDate + datetime.timedelta(days=1)).order_by("momento").last() )
                                    # O datetime.timedelta(days=1) é necessário pois temos de checar passadas 24 horas, senão vale começo do dia

    # Só o próprio orientador pode editar uma avaliação
    if projeto.orientador:
        editor = request.user == projeto.orientador.user
    else:
        editor = False

    exame = Exame.objects.get(titulo="Relato Quinzenal")

    if request.method == "POST":

        if editor:

            avaliacoes = dict(filter(lambda elem: elem[0][:3] == "op.", request.POST.items()))
            
            avaliacao_negativa = False
            for aval in avaliacoes:

                relato_id = int(aval.split('.')[1])
                relato = get_object_or_404(Relato, pk=relato_id)

                obj_nota = float(request.POST[aval])  # Seria melhor decimal.
                
                if obj_nota != relato.avaliacao:
                    relato.avaliacao = obj_nota
                    if( -0.5 < obj_nota < 0.5 ): # Para testar se zero (preciso melhorar isso)
                        avaliacao_negativa = True
                    if relato.momento_avaliacao is None:  # Se o relato não tiver sido avaliado ainda
                        relato.momento_avaliacao = datetime.datetime.now()

                # Trata o caso de relato inaceitável, que não é uma nota, mas sim um status do relato
                inaceitavel = request.POST.get("boxInac" + str(relato.id), None)
                if inaceitavel:
                    relato.inaceitavel = True
                else:
                    relato.inaceitavel = False

                feedback = request.POST.get("feedback" + str(relato.id), None)
                if feedback and feedback != "" and feedback != relato.feedback:
                    relato.feedback = feedback

                    # Manda mensagem para estudante
                    corpo_email = f"{relato.alocacao.aluno.user.get_full_name()},<br>\n<br>\n"
                    corpo_email += "&nbsp;&nbsp;&nbsp;&nbsp;Você teve feedbacks do seu relato quinzenal "
                    if projeto.orientador.user.genero == "F":
                        corpo_email += "pela sua orientadora"
                    else:
                        corpo_email += "pelo seu orientador"
                    corpo_email += f" ({projeto.orientador.user.get_full_name()}).<br>\n"
                    corpo_email += "&nbsp;&nbsp;&nbsp;&nbsp;Por favor, observe com muita atenção a fim de melhor entender como você está se saindo no projeto.<br>\n<br>\n"
                    corpo_email += "A percepção do seu desempenho no projeto é: "
                    if relato:
                        if relato.inaceitavel:
                            corpo_email += "<b>Inaceitável</b>"
                        elif relato.avaliacao > 0:
                            corpo_email += "<b>Adequada</b>"
                        elif relato.avaliacao < 0:
                            pass
                            #corpo_email += "[<small>&#8987;</small> AGUARDANDO ORIENTADOR]"
                        else:
                            corpo_email += "<b>Inadequada</b>"
                    # else:
                    #     corpo_email += "[<small>&#10060;</small> NÃO ENTREGUE POR ESTUDANTE]"
                    corpo_email += "<br>\n<br>\n"
                    corpo_email += "Feedback:<br>\n" 
                    corpo_email += "<b>" + htmlizar(feedback) + "</b><br>\n"
                    email_dest = [relato.alocacao.aluno.user.email, projeto.orientador.user.email]  # configuracao.coordenacao.user.email
                    email("Capstone | Feedback de Relato Quinzenal", email_dest, corpo_email)

                elif feedback != relato.feedback:
                    relato.feedback = None

                relato.save()
                

            observacoes = request.POST.get("observacoes", None)

            if observacoes and observacoes != "":
                (obs, _) = Observacao.objects.get_or_create(projeto=projeto,
                                                                avaliador=request.user,
                                                                momento=evento.endDate,  # data marcada do fim do evento
                                                                exame=exame)  # (200, "Relato Quinzenal"),
                obs.observacoes_orientador = observacoes
                obs.save()
            else:
                obs = Observacao.objects.filter(projeto=projeto,
                                          avaliador=request.user,
                                          momento=evento.endDate,  # data marcada do fim do evento
                                          exame=exame).last()
                if obs:
                    obs.delete()
                

            # Dispara aviso a coordenação caso alguma observação ou estudante com dificuldade
            if avaliacao_negativa and (observacoes != ""):

                email_dest = []
                email_dest.append(str(configuracao.coordenacao.user.email))
                email_dest.append(str(projeto.orientador.user.email))

                # Necessário refazer tabela de relatos e alocacoes para mensagens irem corretas
                relatos = []
                for alocacao in alocacoes:
                    relatos.append(Relato.objects.filter(alocacao=alocacao,
                                                momento__gt=evento_anterior.endDate + datetime.timedelta(days=1),
                                                momento__lte=evento.endDate + datetime.timedelta(days=1)).order_by("momento").last() )
                                                # O datetime.timedelta(days=1) é necessário pois temos de checar passadas 24 horas, senão valo começo do dia

                # Manda mensagem para coordenadores
                corpo_email = "<b>-- OBSERVAÇÕES DE ANOTAÇÃO QUINZENAL REALIZADA PELO PROFESSOR --</b><br>\n<br>\n"
                corpo_email += "<b>Projeto:</b> " + projeto.get_titulo() + "<br>\n"
                corpo_email += "<b>Orientador/Coorientador:</b> " + str(request.user) + "<br>\n"
                corpo_email += "<b>Grupo:</b><br>"
                for alocacao, relato in zip(alocacoes, relatos):
                    corpo_email += "&nbsp;&nbsp;&nbsp;&nbsp;\t- " + alocacao.aluno.user.get_full_name() + " (" + alocacao.aluno.get_curso_completo() + ") "
                    if relato:
                        if relato.avaliacao > 0:
                            corpo_email += "[&#x1F44D; Adequado]"
                        elif relato.avaliacao < 0:
                            corpo_email += "[<small>&#8987;</small> AGUARDANDO ORIENTADOR]"
                        else:
                            corpo_email += "[&#x1F44E; Inadequado]"
                    else:
                        corpo_email += "[<small>&#10060;</small> NÃO ENTREGUE POR ESTUDANTE]"
                    corpo_email += "<br>"
                corpo_email += "<hr>"
                corpo_email += "<b>Observações:</b><br>\n" 
                corpo_email += "<div style='padding: 10px; border: 2px solid #DDDDDD;'>" + htmlizar(observacoes) + "</div><br>\n"
                assunto = "Observações de Anotação Quinzenal Realizada pelo orientador"
                email(assunto, email_dest, corpo_email)

            context = {
                "area_principal": True,
                "mensagem": {"pt": "avaliação realizada", "en": "evaluation made"},
            }
            return render(request, "generic_ml.html", context=context)
            
        else:
            return HttpResponseNotFound("<h1>Erro na edição do relato!</h1>")

    else:  # GET

        obs = Observacao.objects.filter(projeto=projeto,
                                        momento__gt=evento_anterior.endDate + datetime.timedelta(days=1),
                                        momento__lte=evento.endDate + datetime.timedelta(days=1),
                                        exame=exame).last()  # (200, "Relato Quinzenal"),
                                        # O datetime.timedelta(days=1) é necessário pois temos de checar passadas 24 horas, senão vale começo do dia
        
        ## Para puxar o respositório informado
        headers = {"Authorization": f"token {settings.GITHUB_TOKEN}"}
        repositorios = []
        gits = puxa_github(projeto)
        for git_url in gits:
            repo_name = git_url.split('/')[-1].replace(".git", "")
            repo_owner = git_url.split('/')[-2]
            if repo_owner and repo_name:
                repo_api_url = f"https://api.github.com/repos/{repo_owner}/{repo_name}"
                response = requests.get(repo_api_url, headers=headers)
                repos = response.json()
                repo_dict = {}
                for chave, valor in repos.items():
                    if chave == "created_at" or chave == "updated_at" or chave == "pushed_at":
                        repo_dict[chave] = datetime.datetime.strptime(valor, "%Y-%m-%dT%H:%M:%SZ")
                    else:
                        repo_dict[chave] = valor
                repositorios.append( (projeto, repo_dict) )

        context = {
            "titulo": { "pt": "Avaliar Relato Quinzenal", "en": "Evaluate Biweekly Report" },
            "editor": editor,
            "projeto": projeto,
            "observacoes": obs.observacoes_orientador if obs else None,
            "alocacoes_relatos": zip(alocacoes, relatos),
            "evento": evento,
            "evento_anterior": evento_anterior,
            "Observacao": Observacao,
            "Relato": Relato,
            "ia_feedback": Estrutura.loads(nome="IA Feedback"),
            "repositorios": repositorios,
        }
        return render(request, "professores/relato_avaliar.html", context=context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def objetivo_editar(request, primarykey):
    """Edita um objetivo de aprendizado."""
    objetivo = get_object_or_404(ObjetivosDeAprendizagem, pk=primarykey)

    if request.method == "POST":
        context = {
            "area_principal": True,
            "bancas_index": True,
        }
        return render(request, "generic_ml.html", context=context)

    context = {
            "titulo": {"pt": "Editar Objetivo de Aprendizagem", "en": "Edit Learning Goal"},
            "objetivo": objetivo,
        }
    return render(request, "professores/objetivo_editar.html", context)


@login_required
@permission_required("projetos.view_objetidosdeaprendizagem", raise_exception=True)
def objetivos_rubricas(request):
    """Exibe os objetivos e rubricas."""

    if request.method == "POST":
        if "edicao" not in request.POST:
            return HttpResponse("Algum erro não identificado.", status=401)
        ano, semestre = map(int, request.POST["edicao"].split('.'))

        context = {
            "objetivos": get_objetivos_atuais_cache(ano, semestre),
            "niveis_objetivos": Estrutura.loads(nome="Níveis de Objetivos"),
        }

    else:
        context = {
            "titulo": {"pt": "Objetivos de Aprendizagem e Rubricas", "en": "Learning Goals and Rubrics"},
            "edicoes": get_edicoes(Projeto)[0],
        }

    return render(request, "professores/objetivos_rubricas.html", context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def planos_de_orientacao(request, prof_id=None):
    """Mostra os planos de orientação do professor."""
    if prof_id and request.user.tipo_de_usuario == 4:  # Administrador
        professor = get_object_or_404(Professor, pk=prof_id)
    else:
        professor = request.user.professor

    context = {
        "titulo": {"pt": "Planos de Orientação", "en": "Advising Plans"},
        "projetos": Projeto.objects.filter(orientador=professor).order_by("-ano", "-semestre"),
        "template": Documento.objects.filter(tipo_documento__sigla="TPO").last(),  # Template de Plano de Orientação
        "professor": professor,
    }
    return render(request, "professores/planos_de_orientacao.html", context=context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def planos_de_orientacao_todos(request):
    """Formulários com os projetos e planos de orientação dos professores orientadores."""
    usuario_sem_acesso(request, (4,)) # Soh Parc Adm

    if request.method == "POST":

        if "edicao" not in request.POST:
            return HttpResponse("Algum erro não identificado.", status=401)

        projetos = Projeto.objects.all()

        edicao = request.POST["edicao"]
        if edicao != "todas":
            ano, semestre = edicao.split('.')
            projetos = projetos.filter(ano=ano, semestre=semestre)
            
        context = {
            "administracao": True,
            "projetos": projetos,
        }

    else:
        context = {
                "titulo": {"pt": "Planos de Orientação", "en": "Orientation Plans"},
                "administracao": True,
                "edicoes": get_edicoes(Projeto)[0],
            }

    return render(request, "professores/planos_de_orientacao_todos.html", context=context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def resultado_projetos_edicao(request, edicao):
    """Mostra os resultados das avaliações (Bancas) para uma edição."""
    try:
        ano, semestre = map(int, edicao.split('.'))
    except ValueError:
        return HttpResponseNotFound("<h1>Erro em identificar ano e semestre!</h1>")
    return resultado_projetos_intern(request, ano, semestre)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def resultado_projetos(request):
    """Mostra os resultados das avaliações (Bancas)."""
    return resultado_projetos_intern(request)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def resultado_meus_projetos(request):
    """Mostra os resultados das avaliações somente do professor (Bancas)."""
    return resultado_projetos_intern(request, professor=request.user.professor)


@login_required
@permission_required("projetos.view_avaliacao2", raise_exception=True)
def resultado_p_certificacao(request):
    if request.method == "POST":

        if "edicao" not in request.POST:
            return HttpResponse("Algum erro não identificado.", status=401)
        
        edicao = request.POST["edicao"]
        projetos = Projeto.objects.filter(avancado=None)  # Não inclui projetos avançados, pois eles não participam da certificação
        if edicao != "todas":
            ano, semestre = map(int, edicao.split('.'))
            projetos = projetos.filter(ano=ano, semestre=semestre)
        else:
            ano, semestre = 0, 0

        recomendacoes = {nome: [] for nome in ["Banca Final", "Banca Intermediária"]}
        notas = {nome: [] for nome in ["Falconi"]}
        apto = []

        for projeto in projetos:
            projeto_apto = True
            bi = Banca.objects.filter(projeto=projeto, tipo_evento__sigla="BI").last()
            if bi:
                rec = bi.get_recomendacao_destaque()
                recomendacoes["Banca Intermediária"].append(rec)
                if not rec["tudo_destaque"]:
                    projeto_apto = False
            else:
                recomendacoes["Banca Intermediária"].append(None)
            bf = Banca.objects.filter(projeto=projeto, tipo_evento__sigla="BF").last()
            if bf:
                rec = bf.get_recomendacao_destaque()
                recomendacoes["Banca Final"].append(rec)
                if not rec["tudo_destaque"]:
                    projeto_apto = False
            else:
                recomendacoes["Banca Final"].append(None)

            # Banca Intermediária
            aval_i = Avaliacao2.objects.filter(projeto=projeto, exame__sigla="BI")  # BI

            # Banca Falconi
            aval_b = Avaliacao2.objects.filter(projeto=projeto, exame__sigla="F")  # Falc.
            banca_info = get_banca_estudante(aval_b, ano=projeto.ano, semestre=projeto.semestre)
            
            nota_b = banca_info["media"]
            peso = banca_info["peso"]
            avaliadores = banca_info["avaliadores"]
            nota_incompleta, banca = get_banca_incompleta(projeto=projeto, sigla="F", avaliadores=avaliadores)

            certificacao = ""
            if nota_b >= 8:
                certificacao = "E"  # Excelencia FALCONI-INSPER
            elif nota_b >= 6:
                certificacao = "D"  # Destaque FALCONI-INSPER

            notas["Falconi"].append({
                                #"avaliadores": "{0}".format(nomes),
                                "avaliadores": avaliadores,
                                "nota_texto": "{0:5.2f}".format(nota_b) if avaliadores else "",
                                "nota": nota_b,
                                "certificacao": certificacao,
                                "nota_incompleta": nota_incompleta,
                                "banca": banca,
                                "peso": peso,
                                })
            apto.append(projeto_apto)
        
        tabela = zip(projetos,
                     apto,
                     recomendacoes["Banca Intermediária"],
                     recomendacoes["Banca Final"],
                     notas["Falconi"]
                    )

        context = {
                "tabela": tabela,
                "edicao": edicao,
            }

    else:
        edicoes = get_edicoes(Projeto)[0]

        try:
            regulamento = Documento.objects.filter(tipo_documento__sigla="RCF").order_by("-data").last()  # Regulamento da Certificação Falconi
        except Documento.DoesNotExist:
            regulamento = None

        informacoes = [
            ("#ProjetosTable tr > *:nth-child(3)", "Período", "Semester"),
            ("#ProjetosTable tr > *:nth-child(4)", "Orientador", "Advisor"),
            ("""#ProjetosTable tr > *:nth-child(5),
                #ProjetosTable tr > *:nth-child(6)""", "Recomendações", "Recommendations"),
            (".grupo", "Grupo", "Group"),
            (".email", "e-mail", "e-mail", "grupo"),
            (".curso", "curso", "program", "grupo"),
        ]

        context = {
            "titulo": {"pt": "Resultado para Certificação", "en": "Certification Results"},
            "edicoes": edicoes,
            "informacoes": informacoes,
            "regulamento": regulamento,
        }

    return render(request, "professores/resultado_p_certificacao.html", context)



@login_required
@permission_required("users.altera_professor", raise_exception=True)
def todos_professores(request):
    """Exibe todas os professores que estão cadastrados."""
    context = {
            "professores": Professor.objects.all(),
            "cabecalhos": [{ "pt": "Nome", "en": "Name", },
                           { "pt": "e-mail", "en": "e-mail", },
                           { "pt": "Áreas", "en": "Areas", },
                           { "pt": "Bancas", "en": "Examination Boards", },
                           { "pt": "Orientações", "en": "Advising", },
                           { "pt": "Coorientações", "en": "Co-Advising", },
                           { "pt": "Documentos Públicos", "en": "Public Documents", },
                           { "pt": "Links", "en": "Links", },],
            "titulo": { "pt": "Professores", "en": "Professors", },
        }

    return render(request, "professores/todos_professores.html", context)


@login_required
@transaction.atomic
@permission_required("users.altera_professor", raise_exception=True)
def ver_pares_projeto(request, projeto_id, momento):
    """Permite visualizar a avaliação de pares."""

    projeto = get_object_or_404(Projeto.objects.select_related("orientador__user"), pk=projeto_id)  # Projeto com orientador e usuário pré-carregados
    alocacoes_qs = Alocacao.objects.filter(projeto=projeto).select_related("aluno__user")  # Alocações com aluno e usuário pré-carregados
    tipo = 0 if momento == "intermediaria" else 1

    # Permissão: apenas orientador do projeto ou admin
    eh_orientador = projeto.orientador_id is not None and request.user == projeto.orientador.user
    if not eh_orientador and not request.user.eh_admin:
        return HttpResponse("Somente o próprio orientador pode confirmar uma avaliação de pares.", status=401)

    # Marcando que orientador viu avaliação
    somente_leitura = request.GET.get("somente_leitura") == "1"
    editor = eh_orientador and not somente_leitura
    if editor:
        agora = timezone.now()
        if momento == "intermediaria":
            Alocacao.objects.filter(projeto=projeto, avaliacao_intermediaria__isnull=True).update(avaliacao_intermediaria=agora)
        else:
            Alocacao.objects.filter(projeto=projeto, avaliacao_final__isnull=True).update(avaliacao_final=agora)

        if request.method == "POST":
            aloc_ids = list(alocacoes_qs.values_list("id", flat=True))
            existentes = {fp.alocacao_id: fp for fp in FeedbackPares.objects.filter(alocacao_id__in=aloc_ids, tipo=tipo)}

            for alocacao in alocacoes_qs:
                feedback = request.POST.get(f"feedback{alocacao.id}")
                if feedback and feedback.strip():
                    fp = existentes.get(alocacao.id)
                    if not fp:
                        fp = FeedbackPares(alocacao=alocacao, tipo=tipo)
                        existentes[alocacao.id] = fp
                    if fp.feedback != feedback:
                        fp.feedback = feedback
                        fp.momento = agora
                        fp.save()

                        # Manda mensagem para estudante
                        corpo_email = render_message("Feedback Avaliação de Pares", {"alocacao": alocacao, "feedback": feedback})
                        email_dest = [alocacao.aluno.user.email, alocacao.projeto.orientador.user.email]
                        email("Capstone | Feedback de Avaliação de Pares", email_dest, corpo_email)
                else:
                    # Sem feedback: remove registro existente, se houver
                    fp = existentes.get(alocacao.id)
                    if fp:
                        fp.delete()

            # Mensagem que feedbacks foram enviados
            context = {
                "area_principal": True,
                "mensagem": {"pt": "feedbacks enviados", "en": "feedbacks sent"},
            }
            return render(request, "generic_ml.html", context=context)

    # Momento verificado (timestamp agregado)
    if momento == "intermediaria":
        verificada = alocacoes_qs.aggregate(v=Max("avaliacao_intermediaria"))['v']
    else:
        verificada = alocacoes_qs.aggregate(v=Max("avaliacao_final"))['v']

    colegas = get_pares_colegas(projeto, tipo)

    entregas = [resposta[1] for resposta in Pares.TIPO_ENTREGA]
    iniciativas = [resposta[1] for resposta in Pares.TIPO_INICIATIVA]
    comunicacoes = [resposta[1] for resposta in Pares.TIPO_COMUNICACAO]

    tipo_pt = "Intermediária" if momento == "intermediaria" else "Final"
    tipo_en = "Intermediate" if momento == "intermediaria" else "Final"

    context = {
        "titulo": {"pt": f"Avaliação de Pares {tipo_pt}", "en": f"{tipo_en} Peer Evaluation"},
        "alocacoes": alocacoes_qs,
        "colegas": colegas,
        "momento": momento,
        "projeto": projeto,
        "msg_aval_pares": get_object_or_404(Carta, sigla="MAP"),
        "entregas": entregas,
        "iniciativas": iniciativas,
        "comunicacoes": comunicacoes,
        "FeedbackPares": FeedbackPares,
        "verificada": verificada,
        "editor": editor,
        "somente_leitura": somente_leitura,
        "tipo_aval": {"pt": f"Avaliação de Pares {tipo_pt}", "en": f"{tipo_en} Peer Evaluation"},
    }

    return render(request, "professores/ver_pares_projeto.html", context)
