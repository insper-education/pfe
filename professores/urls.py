#!/usr/bin/env python
# pylint: disable=C0103
"""
Desenvolvido para o Projeto Final de Engenharia.

Autor: Luciano Pereira Soares <lpsoares@insper.edu.br>
Data: 15 de Dezembro de 2020
"""

from django.urls import path

from . import views
from . import ajax_views

urlpatterns = [
    path("", views.index_professores, name="index_professores"),  # pagina inicial
    path("professores", views.index_professores, name="professores"),
    path("agendamento_encontro/<int:encontro_id>", views.agendamento_encontro, name="agendamento_encontro"),
    path("avaliacoes_pares/", views.avaliacoes_pares, name="avaliacoes_pares"),
    path("avaliacoes_pares/<str:prof_id>", views.avaliacoes_pares, name="avaliacoes_pares"),
    path("avaliacoes_pares/<str:prof_id>/<str:proj_id>", views.avaliacoes_pares, name="avaliacoes_pares"),
    path("analise_pares", views.analise_pares, name="analise_pares"),
    path("avaliar_entregas/", views.avaliar_entregas, name="avaliar_entregas"),
    path("avaliar_entregas/<str:prof_id>", views.avaliar_entregas, name="avaliar_entregas"),
    path("aulas_tabela/", views.aulas_tabela, name="aulas_tabela"),
    path("avaliar_bancas/", views.avaliar_bancas, name="avaliar_bancas"),
    path("avaliar_bancas/<str:prof_id>", views.avaliar_bancas, name="avaliar_bancas"),
    path("bancas_alocadas/", views.bancas_alocadas, name="bancas_alocadas"),
    path("banca_ver/<int:primarykey>", views.banca_ver, name="banca_ver"),
    path("bancas_index/", views.bancas_index, name="bancas_index"),
    path("bancas_index/<int:prof_id>", views.bancas_index, name="bancas_index"),
    path("bancas_lista/", views.bancas_lista, name="bancas_lista"),
    path("bancas_lista/<str:edicao>", views.bancas_lista, name="bancas_lista"),
    path("bancas_tabela_alocacao/", views.bancas_tabela_alocacao, name="bancas_tabela_alocacao"),
    path("bancas_tabela_alocacao_completa/", views.bancas_tabela_alocacao_completa, name="bancas_tabela_alocacao_completa"),
    path("bancas_criar/", views.bancas_criar, name="bancas_criar"),
    path("bancas_criar/<str:data>", views.bancas_criar, name="bancas_criar"),
    path("bancas_editar/", views.bancas_editar, name="bancas_editar"),
    path("bancas_editar/<int:primarykey>", views.bancas_editar, name="bancas_editar"),
    path("banca/<slug:slug>", views.banca, name="banca"),
    path("banca_avaliar/<slug:slug>/wizard/", views.rubrica_evidencias, name="rubrica_evidencias"),
    path("banca_avaliar/<slug:slug>", views.banca_avaliar, name="banca_avaliar"),
    path("banca_avaliar/<slug:slug>/<int:documento_id>", views.banca_avaliar, name="banca_avaliar"),
    path("coorientacoes_alocadas/", views.coorientacoes_alocadas, name="coorientacoes_alocadas"),
    path("coorientadores_tabela_completa/", views.coorientadores_tabela_completa, name="coorientadores_tabela_completa"),
    path("coorientadores_tabela/", views.coorientadores_tabela, name="coorientadores_tabela"),
    path("dinamicas_index/", views.dinamicas_index, name="dinamicas_index"),
    path("dinamicas_index/<str:facilit_id>", views.dinamicas_index, name="dinamicas_index"),
    path("dinamicas_criar/", views.dinamicas_criar, name="dinamicas_criar"),
    path("dinamicas_criar/<str:data>", views.dinamicas_criar, name="dinamicas_criar"),
    path("dinamicas_editar/", views.dinamicas_editar, name="dinamicas_editar"),
    path("dinamicas_editar/<int:primarykey>", views.dinamicas_editar, name="dinamicas_editar"),
    path("dinamicas_editar_edicao/<str:edicao>", views.dinamicas_editar_edicao, name="dinamicas_editar_edicao"),
    path("dinamicas_lista/", views.dinamicas_lista, name="dinamicas_lista"),
    path("dinamicas_lista/<str:edicao>", views.dinamicas_lista, name="dinamicas_lista"),
    path("encontro_feedback/<int:pk>", views.encontro_feedback, name="encontro_feedback"),
    path("entrega_avaliar/<int:composicao_id>/<int:projeto_id>", views.entrega_avaliar, name="entrega_avaliar"),
    path("entrega_avaliar/<int:composicao_id>/<int:projeto_id>/<int:estudante_id>", views.entrega_avaliar, name="entrega_avaliar"),
    path("informe_bancas/<str:sigla>", views.informe_bancas, name="informe_bancas"),
    path("planos_de_orientacao/", views.planos_de_orientacao, name="planos_de_orientacao"),
    path("planos_de_orientacao/<int:prof_id>", views.planos_de_orientacao, name="planos_de_orientacao"),
    path("mentorias_alocadas/", views.mentorias_alocadas, name="mentorias_alocadas"),
    path("mensagem_email/<str:tipo>/<int:primarykey>", views.mensagem_email, name="mensagem_email"),
    path("mentorias_tabela/", views.mentorias_tabela, name="mentorias_tabela"),
    path("objetivo_editar/<int:primarykey>", views.objetivo_editar, name="objetivo_editar"),
    path("objetivos_rubricas/", views.objetivos_rubricas, name="objetivos_rubricas"),
    path("orientadores_tabela/", views.orientadores_tabela, name="orientadores_tabela"),
    path("orientadores_tabela_completa/", views.orientadores_tabela_completa, name="orientadores_tabela_completa"),
    path("orientacoes_alocadas/", views.orientacoes_alocadas, name="orientacoes_alocadas"),
    path("planos_de_orientacao_todos/", views.planos_de_orientacao_todos, name="planos_de_orientacao_todos"),
    path("pendencias_professores/", views.pendencias_professores, name="pendencias_professores"),
    path("relato_avaliar/<int:projeto_id>/<int:evento_id>", views.relato_avaliar, name="relato_avaliar"),
    path("relatos_quinzenais/", views.relatos_quinzenais, name="relatos_quinzenais"),
    path("relatos_quinzenais/<str:todos>", views.relatos_quinzenais, name="relatos_quinzenais"),
    path("alocacoes_semanais/", views.alocacoes_semanais, name="alocacoes_semanais"),
    path("alocacoes_semanais/<str:todos>", views.alocacoes_semanais, name="alocacoes_semanais"),
    path("resultado_bancas/", views.resultado_bancas, name="resultado_bancas"),
    path("resultado_meus_projetos/", views.resultado_meus_projetos, name="resultado_meus_projetos"),
    path("resultado_projetos/", views.resultado_projetos, name="resultado_projetos"),
    path("resultado_projetos/<str:edicao>", views.resultado_projetos_edicao, name="resultado_projetos_edicao"),
    path("resultado_p_certificacao/", views.resultado_p_certificacao, name="resultado_p_certificacao"),
    path("todos_professores/", views.todos_professores, name="todos_professores"),
    path("ver_pares_projeto/<int:projeto_id>/<str:momento>", views.ver_pares_projeto, name="ver_pares_projeto"),

    # AJAX Endpoints
    path("ajax/retorna_bancas/", ajax_views.retorna_bancas, name="retorna_bancas"),
    path("ajax/atualiza_banca/", ajax_views.atualiza_banca, name="atualiza_banca"),
    path("ajax/atualiza_dinamica/", ajax_views.atualiza_dinamica, name="atualiza_dinamica"),
    path("ajax/permite_agendar_mentorias/", ajax_views.permite_agendar_mentorias, name="permite_agendar_mentorias"),
    path("ajax/verifica_membro_banca/", ajax_views.verifica_membro_banca, name="verifica_membro_banca"),
    path("ajax/atualiza_visibilidade_tematica/", ajax_views.atualiza_visibilidade_tematica, name="atualiza_visibilidade_tematica"),
]
