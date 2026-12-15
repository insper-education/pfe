from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.urls import reverse

from administracao.alocacao_grupos import ESCALA_PONTOS, otimizar_grupos
from administracao.models import TextgraderAccessLog
from projetos.models import Organizacao, Projeto, Proposta


class FecharConexoesTemplateTests(SimpleTestCase):
    def test_renderiza_projetos_sem_organizacao_ou_proposta(self):
        organizacao = Organizacao(pk=3, nome="Organização cadastrada")
        organizacao._prefetched_objects_cache = {"parceiro_set": []}
        projetos = [
            Projeto(pk=1),
            Projeto(pk=2, proposta=Proposta(
                nome_organizacao="Parceiro informado",
                contatos_tecnicos="Contato técnico",
                contatos_administrativos="Contato administrativo",
            )),
            Projeto(pk=3, proposta=Proposta(
                pk=3, organizacao=organizacao, titulo="Projeto com organização",
                contatos_tecnicos="Contato técnico",
                contatos_administrativos="Contato administrativo",
            )),
        ]
        html = render_to_string("administracao/fechar_conexoes.html", {"projetos": projetos, "csrf_token": "teste"})

        self.assertIn("Organização não definida", html)
        self.assertIn("Projeto sem proposta vinculada.", html)
        self.assertIn("PROBLEMA NA IDENTIFICAÇÃO DO TÍTULO DO PROJETO", html)
        self.assertIn("Parceiro informado", html)
        self.assertIn("Contato técnico", html)
        self.assertIn(reverse("organizacao_completo", args=[organizacao.pk]), html)
        self.assertIn(f"organizacao={organizacao.pk}&proposta=3", html)
        self.assertNotIn("organizacao=&", html)


class PrepararTextgraderTests(SimpleTestCase):
    def setUp(self):
        self.connection = MagicMock()
        self.connection.vendor = "postgresql"
        self.cursor = self.connection.cursor.return_value.__enter__.return_value
        self.editor = self.connection.schema_editor.return_value.__enter__.return_value
        patcher = patch(
            "administracao.management.commands.preparar_textgrader.connections",
            {"default": self.connection},
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_creates_missing_table(self):
        self.cursor.fetchone.return_value = None

        call_command("preparar_textgrader", stdout=StringIO())

        self.editor.execute.assert_called_once_with("CREATE SCHEMA IF NOT EXISTS textgrader")
        self.editor.create_model.assert_called_once_with(TextgraderAccessLog)

    def test_preserves_existing_table(self):
        self.cursor.fetchone.return_value = ("r",)

        call_command("preparar_textgrader", stdout=StringIO())

        self.connection.schema_editor.assert_not_called()

    def test_rejects_non_table_relation(self):
        self.cursor.fetchone.return_value = ("v",)

        with self.assertRaises(CommandError):
            call_command("preparar_textgrader", stdout=StringIO())
        self.connection.schema_editor.assert_not_called()

    def test_requires_postgresql(self):
        self.connection.vendor = "sqlite"

        with self.assertRaises(CommandError):
            call_command("preparar_textgrader", stdout=StringIO())
        self.connection.cursor.assert_not_called()


class OtimizarGruposTests(SimpleTestCase):
    def resolver(self, pontos, vagas):
        pontos = {par: (nota * ESCALA_PONTOS, curso) for par, (nota, curso) in pontos.items()}
        with patch("administracao.alocacao_grupos._carregar_preferencias", return_value=(pontos, vagas)):
            return otimizar_grupos([], []).alocacoes

    def test_considera_disputa_por_estudante_entre_propostas(self):
        pontos = {
            (1, 1): (100, None),
            (1, 2): (84, None),
            (2, 1): (100, None),
            (3, 1): (100, None),
            (4, 1): (100, None),
            (5, 2): (100, None),
            (6, 2): (100, None),
        }
        vagas = {1: [set()] * 4, 2: [set()] * 4}
        self.assertEqual(self.resolver(pontos, vagas), {1: 2, 2: 1, 3: 1, 4: 1, 5: 2, 6: 2})

    def test_perfil_de_curso_ocupa_uma_vaga_por_estudante(self):
        pontos = {
            (aluno, 1): (100, curso)
            for aluno, curso in enumerate([1, 1, 1, 1, 2, 3, 4], start=1)
        }
        alocacoes = self.resolver(pontos, {1: [{1}, {2}, {3}, {4}]})
        self.assertEqual(len(alocacoes), 4)
        self.assertTrue({5, 6, 7}.issubset(alocacoes))

    def test_prefere_quatro_estudantes_quando_as_preferencias_sao_iguais(self):
        pontos = {(aluno, proposta): (100, None) for aluno in range(1, 13) for proposta in range(1, 5)}
        vagas = {proposta: [set()] * 4 for proposta in range(1, 5)}
        alocacoes = self.resolver(pontos, vagas)
        self.assertEqual(len(alocacoes), 12)
        self.assertEqual(len(set(alocacoes.values())), 3)
