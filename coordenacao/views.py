#!/usr/bin/env python
"""
Desenvolvido para o Projeto Final de Engenharia.

Autor: Luciano Pereira Soares <lpsoares@insper.edu.br>
Data: 10 de Setembro de 2025
"""

import datetime
import logging
from decimal import Decimal, InvalidOperation

from django.contrib.auth.decorators import login_required, permission_required
from django.shortcuts import render, get_object_or_404
from django.http import JsonResponse, HttpResponse

from academica.support import filtra_entregas_aulas
from academica.support5 import filtra_composicoes
from academica.models import Composicao

from projetos.models import Evento, Projeto, Avaliacao2, Configuracao, Observacao, Documento

from users.support import get_edicoes

# Get an instance of a logger
logger = logging.getLogger("django")


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def index_coordenacao(request):
    """Mostra página principal do usuário coordenador."""

    context = {
        "titulo": {"pt": "Área da Coordenação", "en": "Coordination Area"},
    }
    if "/coordenacao/coordenacao" in request.path:
        return render(request, "coordenacao/coordenacao.html", context=context)
    else:
        return render(request, "coordenacao/index_coordenacao.html", context=context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def edita_aula(request, primarykey=None):
    """Mostra página para editar uma aula."""

    if primarykey is None or not request.user.eh_admin:
        return HttpResponse("Erro", status=401)
    
    evento = get_object_or_404(Evento, pk=primarykey)

    if request.headers.get("X-Requested-With") == "XMLHttpRequest" and request.method == "POST": # Ajax check
        evento.questao_problema_desafio = request.POST.get("questao_problema_desafio", "").strip()
        evento.atividade = request.POST.get("atividade", "").strip()
        evento.evidencias_de_aprendizado = request.POST.get("evidencias_de_aprendizado", "").strip()
        evento.descricao = request.POST.get("descricao", "").strip()
        evento.save()
        return JsonResponse({"atualizado": True,})
        
    context = {
        "Evento": Evento,
        "evento": evento,
        "url": request.get_full_path(),
    }
    return render(request, "coordenacao/edita_aula.html", context)


@login_required
@permission_required("users.view_administrador", raise_exception=True)
def avaliacao_coordenacao(request):
    """Mostra página para avaliação da coordenação.
       Inclui atividades em aula e outras evidências de aprendizado, para fins de avaliação do curso.
    """

    configuracao = get_object_or_404(Configuracao)
    edicoes = get_edicoes(Projeto)[0]
    edicao_padrao = f"{configuracao.ano}.{configuracao.semestre}"

    edicao = request.GET.get("edicao") if request.method == "GET" else request.POST.get("edicao")
    if not edicao:
        edicao = edicao_padrao

    if edicao == "todas":
        projetos = Projeto.objects.exclude(orientador=None).prefetch_related(
            "proposta__organizacao",
            "orientador__user",
            "alocacao_set__aluno__user",
            "encontro_set__facilitador",
            "encontro_set__tematica",
        ).distinct()
        ano = None
        semestre = None
    else:
        try:
            ano, semestre = map(int, edicao.split("."))
        except (ValueError, AttributeError):
            return HttpResponse("Edição inválida.", status=400)

        projetos = Projeto.objects.filter(
            ano=ano,
            semestre=semestre,
        ).exclude(orientador=None).prefetch_related(
            "proposta__organizacao",
            "orientador__user",
            "alocacao_set__aluno__user",
            "encontro_set__facilitador",
            "encontro_set__tematica",
        )

    composicao_coord = None
    peso_padrao = Decimal("5.00")
    if edicao != "todas":
        composicoes_coord = filtra_composicoes(
            Composicao.objects.filter(coordenacao=True).select_related("exame"),
            ano,
            semestre,
        )
        composicao_coord = composicoes_coord.first()
        if composicao_coord and composicao_coord.peso_set.exists() and composicao_coord.peso_set.first().peso is not None:
            peso_padrao = Decimal(str(composicao_coord.peso_set.first().peso))

    # Autosave de nota em campo único (chamado via AJAX)
    if request.method == "POST" and request.headers.get("X-Requested-With") == "XMLHttpRequest" and request.POST.get("action") == "save_nota":
        if edicao == "todas":
            return JsonResponse({"ok": False, "erro": "Selecione uma edição específica para lançar nota."}, status=400)

        projeto_id = request.POST.get("projeto_id")
        valor = request.POST.get("nota", "").strip().replace(",", ".")
        observacao = request.POST.get("observacao", "").strip()

        if not projeto_id:
            return JsonResponse({"ok": False, "erro": "Projeto não informado."}, status=400)
        if not composicao_coord or not composicao_coord.exame:
            return JsonResponse({"ok": False, "erro": "Composição de coordenação não configurada para esta edição."}, status=400)
        nota = None
        if valor != "":
            try:
                nota = Decimal(valor)
            except InvalidOperation:
                return JsonResponse({"ok": False, "erro": "Nota inválida."}, status=400)

            if nota < 0 or nota > 10:
                return JsonResponse({"ok": False, "erro": "A nota deve estar entre 0 e 10."}, status=400)

        if nota is None and not observacao:
            return JsonResponse({"ok": False, "erro": "Informe nota e/ou observação."}, status=400)

        if len(observacao) > 2000:
            return JsonResponse({"ok": False, "erro": "A observação deve ter no máximo 2000 caracteres."}, status=400)

        projeto = get_object_or_404(projetos, pk=projeto_id)
        momento = None

        if nota is not None:
            avaliacao = Avaliacao2.objects.filter(
                projeto=projeto,
                exame=composicao_coord.exame,
                objetivo=None,
                alocacao=None,
            ).order_by("-momento", "-id").first()

            if not avaliacao:
                avaliacao = Avaliacao2(
                    projeto=projeto,
                    exame=composicao_coord.exame,
                    objetivo=None,
                    alocacao=None,
                )

            avaliacao.avaliador = request.user
            avaliacao.nota = nota
            avaliacao.peso = float(peso_padrao)
            avaliacao.momento = datetime.datetime.now()
            avaliacao.save()
            momento = avaliacao.momento

        observacao_qs = Observacao.objects.filter(
            projeto=projeto,
            exame=composicao_coord.exame,
            alocacao=None,
            objetivo=None,
        )

        if observacao:
            observacao_coord = observacao_qs.order_by("-momento").first()
            if not observacao_coord:
                observacao_coord = Observacao(
                    projeto=projeto,
                    exame=composicao_coord.exame,
                    alocacao=None,
                    objetivo=None,
                )
            observacao_coord.avaliador = request.user
            observacao_coord.observacoes_orientador = observacao
            observacao_coord.momento = datetime.datetime.now()
            observacao_coord.save()
            if momento is None:
                momento = observacao_coord.momento
        else:
            observacao_qs.delete()

        return JsonResponse(
            {
                "ok": True,
                "nota": "" if nota is None else str(nota),
                "momento": momento.strftime("%d/%m/%Y %H:%M") if momento else "",
                "mensagem": "Salvo",
            }
        )

    erros = []

    avaliacoes_salvas = {}
    observacoes_salvas = {}
    if composicao_coord and composicao_coord.exame:
        avaliacoes = Avaliacao2.objects.filter(
            exame=composicao_coord.exame,
            objetivo=None,
            alocacao=None,
            projeto__in=projetos,
        ).order_by("projeto_id", "-momento", "-id")
        for avaliacao in avaliacoes:
            if avaliacao.projeto_id not in avaliacoes_salvas:
                avaliacoes_salvas[avaliacao.projeto_id] = avaliacao

        observacoes = Observacao.objects.filter(
            exame=composicao_coord.exame,
            objetivo=None,
            alocacao=None,
            projeto__in=projetos,
        ).order_by("projeto_id", "-momento", "-id")
        for observacao in observacoes:
            if observacao.projeto_id not in observacoes_salvas:
                observacoes_salvas[observacao.projeto_id] = observacao

    dados = []
    hoje = datetime.date.today()
    for projeto in projetos:
        entregas = filtra_entregas_aulas(projeto, hoje)

        # Acesso rápido por siglas canônicas dos documentos finais do projeto.
        entrega_video = Documento.objects.filter(projeto=projeto, tipo_documento__sigla="VP").order_by("-data")
        entrega_banner = Documento.objects.filter(projeto=projeto, tipo_documento__sigla="B").order_by("-data")

        dados.append({
            "projeto": projeto,
            "entregas": entregas,
            "avaliacao": avaliacoes_salvas.get(projeto.id),
            "observacao": observacoes_salvas.get(projeto.id),
            "membros": projeto.alocacao_set.all(),
            "mentorias": projeto.encontro_set.all(),
            "entrega_video": entrega_video,
            "entrega_banner": entrega_banner,
        })

    context = {
        "titulo": {"pt": "Avaliação da Coordenação", "en": "Coordination Evaluation"},
        "edicoes": edicoes,
        "edicao": edicao,
        "selecionada_edicao": edicao,
        "avaliacoes": dados,
        "composicao_coord": composicao_coord,
        "peso_padrao": float(peso_padrao),
        "erros": erros,
    }

    return render(request, "coordenacao/avaliacao_coordenacao.html", context=context)


