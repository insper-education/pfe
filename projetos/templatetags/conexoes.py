#!/usr/bin/env python
"""
Desenvolvido para o Projeto Final de Engenharia
Autor: Luciano Pereira Soares <lpsoares@insper.edu.br>
Data: 5 de Dezembro de 2023
"""

from django import template

from projetos.models import Conexao

register = template.Library()

@register.filter
def get_conexao(conexoes, parceiro):
    """Reúne as funções do parceiro, inclusive em conexões antigas duplicadas."""
    vinculos = [conexao for conexao in conexoes if conexao.parceiro_id == parceiro.pk]
    return {papel: any(getattr(conexao, papel) for conexao in vinculos) for papel in Conexao.papel}


@register.filter
def historico_funcoes(conexoes):
    """Exibe uma linha por projeto, reunindo os papéis de conexões duplicadas."""
    papeis = ("gestor_responsavel", "mentor_tecnico", "recursos_humanos")
    projetos = {}
    for conexao in conexoes or ():
        _, funcoes = projetos.setdefault(conexao.projeto_id, (conexao.projeto, set()))
        funcoes.update(papel for papel in papeis if getattr(conexao, papel))

    linhas = []
    for projeto, funcoes in projetos.values():
        if funcoes:
            siglas = ", ".join(Conexao.papel[papel]["sigla"] for papel in papeis if papel in funcoes)
            linhas.append(f"{projeto.get_edicao} · {projeto.get_titulo()} · {siglas}")
    return "\n".join(linhas)
