#!/usr/bin/env python
"""
Desenvolvido para o Projeto Final de Engenharia
Autor: Luciano Pereira Soares <lpsoares@insper.edu.br>
Data: 15 de Maio de 2019
"""

from django.test import SimpleTestCase

from projetos.models import Organizacao, Projeto, Proposta


class ProjetoTituloTests(SimpleTestCase):
    def test_exibe_titulo_original_quando_a_proposta_nao_tem_organizacao(self):
        projeto = Projeto(proposta=Proposta(titulo="Título da proposta"))

        self.assertEqual(projeto.get_titulo_org(), "[ORG. NÃO DEFINIDA] Título da proposta")

    def test_exibe_titulo_final_quando_o_projeto_nao_tem_proposta(self):
        projeto = Projeto(titulo_final="Título final")

        self.assertEqual(projeto.get_titulo_org(), "[ORG. NÃO DEFINIDA] Título final")

    def test_exibe_rotulo_padrao_quando_proposta_e_titulo_estao_ausentes(self):
        self.assertEqual(
            Projeto().get_titulo_org(),
            "[ORG. NÃO DEFINIDA] PROBLEMA NA IDENTIFICAÇÃO DO TÍTULO DO PROJETO",
        )

    def test_exibe_sigla_e_prioriza_titulo_final(self):
        proposta = Proposta(titulo="Título da proposta", organizacao=Organizacao(sigla="ORG"))
        projeto = Projeto(proposta=proposta, titulo_final="Título final")

        self.assertEqual(projeto.get_titulo_org(), "[ORG] Título final")
