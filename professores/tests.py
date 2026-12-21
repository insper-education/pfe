from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
import json
from threading import Event, local
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock, patch

from googleapiclient.errors import HttpError
from django.db import close_old_connections
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from academica.models import Composicao, Exame, Peso
from administracao.models import TipoEvento
from projetos.models import Avaliacao2, Avaliacao_Velha, Banca, Configuracao, ObjetivosDeAprendizagem, Projeto
from users.models import Alocacao, Aluno, PFEUser, Professor
from .support import (
    _sync_banca_google_calendar, bloqueia_avaliacao, editar_banca,
    gerar_meet_encontro, mensagem_convite_encontro, mensagem_edicao_banca, move_avaliacoes,
)
from .forms import DinamicasForm
from .views import (
    avaliar_entregas, banca_avaliar, bancas_criar, bancas_editar,
    dinamicas_criar, dinamicas_editar, dinamicas_editar_edicao,
)

from .rubricas_evidencias import (
    RubricConfigError,
    calculate_maximum_grade,
    calculate_path,
    load_rubric_config,
    validate_rubric_config,
)


class RubricaEvidenciasEngineTests(SimpleTestCase):
    """Testes do fluxo condicional de limites para execução técnica."""

    def setUp(self):
        self.config = load_rubric_config("execucao-tecnica")

    def test_carrega_fluxo_booleano_condicional(self):
        rubric = self.config["rubric"]
        self.assertEqual(rubric["presentation"], "conditional_boolean")
        self.assertEqual(
            [node["id"] for node in rubric["nodes"]][-1],
            "revisao",
        )

    def test_resposta_nao_encerra_o_fluxo(self):
        path = calculate_path(self.config, {"exec_testes": ["nao"]})
        self.assertEqual(path, ["exec_testes", "org_metodologia"])

    def test_limites_progressivos(self):
        cases = [
            ({"exec_testes": ["nao"]}, "I"),
            ({"exec_testes": ["sim"], "exec_prototipo": ["nao"]}, "D"),
        ]
        for answers, maximum_grade in cases:
            with self.subTest(answers=answers):
                self.assertEqual(calculate_maximum_grade(self.config, answers), maximum_grade)

    def test_detecta_limite_invalido(self):
        config = deepcopy(self.config)
        config["rubric"]["nodes"][0]["options"][0]["maximum_grade"] = "Z"
        with self.assertRaises(RubricConfigError):
            validate_rubric_config(config)


@override_settings(GOOGLE_CALENDAR_ID="calendario@example.com")
class GoogleMeetBancaTests(SimpleTestCase):
    def setUp(self):
        self.banca = Mock(
            id=42, startDate=datetime(2026, 12, 15, 10),
            endDate=datetime(2026, 12, 15, 11), location="Sala", link="",
            alocacao=None, tipo_evento=SimpleNamespace(nome="Banca", sigla="P"),
            calendar_uid=None, calendar_sequence=0,
        )
        self.banca.get_projeto.return_value = None
        self.banca.membros.return_value = []
        self.url = "https://meet.google.com/abc-defg-hij"

    def test_cria_meet_no_evento_da_banca_e_preserva_na_atualizacao(self):
        service = Mock()
        events = service.events.return_value
        nao_encontrado = HttpError(SimpleNamespace(status=404, reason="Not Found"), b"{}")
        events.get.return_value.execute.side_effect = [
            nao_encontrado,
            {"conferenceData": {"entryPoints": [{"entryPointType": "video", "uri": self.url}]}},
        ]
        events.patch.return_value.execute.side_effect = [nao_encontrado, {"id": "evento"}]
        events.insert.return_value.execute.return_value = {
            "conferenceData": {"entryPoints": [{"entryPointType": "video", "uri": self.url}]}
        }
        with patch("professores.support._google_calendar_service", return_value=(service, "creds")), \
             patch("professores.support.configurar_meet_como_aberto") as abrir:
            resultado = _sync_banca_google_calendar(self.banca, "Banca", [], gerar_meet=True)
            self.banca.link = resultado
            _sync_banca_google_calendar(self.banca, "Banca", [])

        self.assertEqual(resultado, self.url)
        payload = events.insert.call_args.kwargs["body"]
        self.assertEqual(payload["conferenceData"]["createRequest"]["conferenceSolutionKey"]["type"], "hangoutsMeet")
        self.assertTrue(payload["id"])
        self.assertEqual(events.insert.call_args.kwargs["conferenceDataVersion"], 1)
        self.assertNotIn("conferenceData", events.patch.call_args.kwargs["body"])
        self.assertIn(self.url, events.patch.call_args.kwargs["body"]["location"])
        abrir.assert_called_once_with("creds", self.url)

    def test_pedido_pendente_nao_cria_outra_conferencia(self):
        service = Mock()
        events = service.events.return_value
        events.get.return_value.execute.return_value = {
            "conferenceData": {"createRequest": {"status": {"statusCode": "pending"}}}
        }
        events.patch.return_value.execute.return_value = {}
        with patch("professores.support._google_calendar_service", return_value=(service, "creds")):
            self.assertIsNone(_sync_banca_google_calendar(self.banca, "Banca", [], gerar_meet=True))
        self.assertNotIn("conferenceData", events.patch.call_args.kwargs["body"])
        events.insert.assert_not_called()

    def test_substituir_link_remove_conferencia_antiga_do_evento(self):
        service = Mock()
        events = service.events.return_value
        events.get.return_value.execute.return_value = {
            "conferenceData": {"entryPoints": [{"entryPointType": "video", "uri": self.url}]}
        }
        events.patch.return_value.execute.return_value = {"id": "evento"}
        self.banca.link = "https://example.com/outro"
        with patch("professores.support._google_calendar_service", return_value=(service, "creds")):
            _sync_banca_google_calendar(self.banca, "Banca", [])
        self.assertIsNone(events.patch.call_args.kwargs["body"]["conferenceData"])

    def test_link_salvo_antes_do_convite_e_sem_geracao_automatica(self):
        configuracao = SimpleNamespace(limite_salas_bancas=10, coordenacao=None, operacao=None)
        atualizacao = []
        with patch("professores.support.get_object_or_404", return_value=configuracao), \
             patch("professores.support.calcula_interseccao_bancas", return_value=False), \
             patch("professores.support._sync_banca_google_calendar", side_effect=[self.url, "evento", "evento"]) as sincronizar, \
             patch("professores.support.render_message", return_value="Mensagem"), \
             patch("professores.support.email", return_value=None) as email:
            erro = mensagem_edicao_banca(
                self.banca, atualizada=True, enviar=True, gerar_meet=True, atualizacao=atualizacao,
            )
        self.assertIsNone(erro)
        self.assertEqual(self.banca.link, self.url)
        self.assertIn("Link", atualizacao)
        self.assertIn(self.url, email.call_args.kwargs["calendar_invite"]["content"])
        self.assertTrue(sincronizar.call_args_list[0].kwargs["gerar_meet"])

        self.banca.link = ""
        with patch("professores.support.get_object_or_404", return_value=configuracao), \
             patch("professores.support.calcula_interseccao_bancas", return_value=False), \
             patch("professores.support._sync_banca_google_calendar") as sincronizar, \
             patch("professores.support.render_message", return_value="Mensagem"):
            self.assertIsNone(mensagem_edicao_banca(self.banca, enviar=False))
            sincronizar.assert_not_called()

    def test_falha_ao_gerar_nao_envia_convite(self):
        configuracao = SimpleNamespace(limite_salas_bancas=10, coordenacao=None, operacao=None)
        with patch("professores.support.get_object_or_404", return_value=configuracao), \
             patch("professores.support.calcula_interseccao_bancas", return_value=False), \
             patch("professores.support._sync_banca_google_calendar", return_value=None), \
             patch("professores.support.email") as email:
            erro = mensagem_edicao_banca(self.banca, enviar=True, gerar_meet=True)
        self.assertIn("não foi possível gerar", erro)
        email.assert_not_called()

    def test_gera_link_sem_enviar_convite(self):
        configuracao = SimpleNamespace(limite_salas_bancas=10, coordenacao=None, operacao=None)
        with patch("professores.support.get_object_or_404", return_value=configuracao), \
             patch("professores.support.calcula_interseccao_bancas", return_value=False), \
             patch("professores.support._sync_banca_google_calendar", side_effect=[self.url, "evento"]), \
             patch("professores.support.render_message", return_value="Mensagem"), \
             patch("professores.support.email") as email:
            self.assertIsNone(mensagem_edicao_banca(self.banca, atualizada=True, gerar_meet=True))
        self.assertEqual(self.banca.link, self.url)
        self.banca.save.assert_called_once_with(update_fields=["link"])
        email.assert_not_called()

    def test_link_preenchido_e_checkbox_sao_rejeitados(self):
        request = RequestFactory().post("/", {"tipo": "P", "link": self.url, "gerar_meet": "sim"})
        mensagem, banca, _ = editar_banca(None, request)
        self.assertIn("apague primeiro", mensagem)
        self.assertIsNone(banca)

    def test_checkbox_chega_ao_fluxo_de_criacao_e_edicao(self):
        user = SimpleNamespace(is_authenticated=True, eh_admin=True, has_perms=lambda permissions: True)
        request = RequestFactory().post(
            "/", {"gerar_meet": "sim", "atualizar": "true"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        request.user = user
        with patch("professores.views.editar_banca", return_value=(None, self.banca, [])), \
             patch("professores.views.mensagem_edicao_banca", return_value=None) as mensagem, \
             patch("professores.views.get_object_or_404", return_value=self.banca):
            self.assertTrue(json.loads(bancas_criar(request).content)["atualizado"])
            self.assertTrue(mensagem.call_args.kwargs["gerar_meet"])
            self.assertTrue(json.loads(bancas_editar(request, primarykey=42).content)["atualizado"])
            self.assertTrue(mensagem.call_args.kwargs["gerar_meet"])

    def test_criacao_e_edicao_salvam_link_antes_de_enviar(self):
        user = SimpleNamespace(is_authenticated=True, eh_admin=True, has_perms=lambda permissions: True)
        tipo = self.banca.tipo_evento
        configuracao = SimpleNamespace(limite_salas_bancas=10, coordenacao=None, operacao=None)
        request = RequestFactory().post(
            "/", {"tipo": "P", "inicio": "2026-12-15T10:00", "fim": "2026-12-15T11:00",
                  "local": "Sala", "link": "", "gerar_meet": "sim", "enviar_mensagem": "sim",
                  "atualizar": "true"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        request.user = user
        self.banca.observacoes = None

        def buscar(model, **kwargs):
            return tipo if model is TipoEvento else configuracao

        with patch("professores.support.Banca", return_value=self.banca), \
             patch("professores.support.get_object_or_404", side_effect=buscar), \
             patch("professores.views.get_object_or_404", return_value=self.banca), \
             patch("professores.support.calcula_interseccao_bancas", return_value=False), \
             patch("professores.support._sync_banca_google_calendar", side_effect=[self.url, "evento", "evento"] * 2), \
             patch("professores.support.render_message", return_value="Mensagem"), \
             patch("professores.support.email", return_value=None) as email:
            for view, kwargs in [(bancas_criar, {}), (bancas_editar, {"primarykey": 42})]:
                self.banca.link = ""
                resposta = json.loads(view(request, **kwargs).content)
                self.assertTrue(resposta["atualizado"])
                self.assertIsNone(resposta["error"])
                self.assertEqual(self.banca.link, self.url)
                self.assertIn(self.url, email.call_args.kwargs["calendar_invite"]["content"])


@override_settings(GOOGLE_CALENDAR_ID="calendario@example.com")
class GoogleMeetMentoriaTests(SimpleTestCase):
    def setUp(self):
        self.url = "https://meet.google.com/abc-defg-hij"
        self.dados = {
            "inicio": "2026-12-15T10:00", "fim": "2026-12-15T11:00",
            "local": "Sala", "tematica": "", "projeto": "", "facilitador": "",
        }

    def encontro(self, pk=1, link=""):
        return Mock(
            id=pk, startDate=datetime(2026, 12, 15, 10),
            endDate=datetime(2026, 12, 15, 11), link=link,
            tematica=None, projeto=None, facilitador=None,
        )

    def request(self, dados):
        request = RequestFactory().post("/", dados, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        request.user = SimpleNamespace(is_authenticated=True, eh_admin=True, has_perms=lambda permissions: True)
        return request

    def test_formulario_preserva_link_manual(self):
        form = DinamicasForm({**self.dados, "link": self.url})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["link"], self.url)

    def test_pedido_pendente_reusa_evento_na_nova_tentativa(self):
        service = Mock()
        events = service.events.return_value
        nao_encontrado = HttpError(SimpleNamespace(status=404, reason="Not Found"), b"{}")
        events.get.return_value.execute.side_effect = [
            nao_encontrado,
            {"id": "evento", "conferenceData": {"entryPoints": [{"entryPointType": "video", "uri": self.url}]}},
        ]
        events.insert.return_value.execute.return_value = {
            "id": "evento", "conferenceData": {"createRequest": {"status": {"statusCode": "pending"}}},
        }
        encontro = self.encontro()
        with patch("professores.support._google_calendar_service", return_value=(service, "creds")), \
             patch("professores.support.configurar_meet_como_aberto"):
            self.assertFalse(gerar_meet_encontro(encontro))
            self.assertTrue(gerar_meet_encontro(encontro))
        self.assertEqual(encontro.link, self.url)
        events.insert.assert_called_once()
        self.assertEqual(events.insert.call_args.kwargs["body"]["id"], events.get.call_args.kwargs["eventId"])
        encontro.save.assert_called_once_with(update_fields=["link"])

    def test_cria_multiplas_mentorias_com_um_meet_por_horario(self):
        encontros = [self.encontro(1), self.encontro(2)]
        request = self.request({**self.dados, "criar": "true", "vezes": "2", "gerar_meet": "sim"})
        view = dinamicas_criar.__wrapped__.__wrapped__.__wrapped__
        with patch("professores.views.get_object_or_404"), \
             patch("professores.views.Encontro", side_effect=encontros) as criar, \
             patch("professores.views.gerar_meet_encontro", return_value=True) as gerar:
            resposta = json.loads(view(request).content)
        self.assertTrue(resposta["atualizado"])
        self.assertIsNone(resposta["error"])
        self.assertEqual([call.args[0] for call in gerar.call_args_list], encontros)
        self.assertNotEqual(criar.call_args_list[0].kwargs["startDate"], criar.call_args_list[1].kwargs["startDate"])

    def test_edicao_gera_link_e_rejeita_conflito_com_link_manual(self):
        encontro = self.encontro()
        view = dinamicas_editar.__wrapped__.__wrapped__.__wrapped__
        with patch("professores.views.Encontro.objects.filter") as filtrar, \
             patch("professores.views.get_object_or_404"), \
             patch("professores.views.gerar_meet_encontro", return_value=True) as gerar:
            filtrar.return_value.first.return_value = encontro
            dados = {**self.dados, "atualizar": "true", "gerar_meet": "sim"}
            self.assertTrue(json.loads(view(self.request(dados), primarykey=1).content)["atualizado"])
            gerar.assert_called_once_with(encontro)
            dados["link"] = self.url
            resposta = json.loads(view(self.request(dados), primarykey=1).content)
            self.assertFalse(resposta["atualizado"])
            gerar.assert_called_once()

    def test_criacao_com_link_manual_nao_gera_meet(self):
        encontro = self.encontro()
        request = self.request({**self.dados, "criar": "true", "link": self.url})
        view = dinamicas_criar.__wrapped__.__wrapped__.__wrapped__
        with patch("professores.views.get_object_or_404"), \
             patch("professores.views.Encontro", return_value=encontro), \
             patch("professores.views.gerar_meet_encontro") as gerar:
            resposta = json.loads(view(request).content)
        self.assertTrue(resposta["atualizado"])
        self.assertEqual(encontro.link, self.url)
        gerar.assert_not_called()

    def test_falha_ao_gerar_na_edicao_nao_envia_mensagem(self):
        encontro = self.encontro()
        request = self.request({
            **self.dados, "atualizar": "true", "gerar_meet": "sim", "enviar_mensagem": "sim",
        })
        view = dinamicas_editar.__wrapped__.__wrapped__.__wrapped__
        with patch("professores.views.Encontro.objects.filter") as filtrar, \
             patch("professores.views.get_object_or_404"), \
             patch("professores.views.gerar_meet_encontro", return_value=False), \
             patch("professores.views.email") as email:
            filtrar.return_value.first.return_value = encontro
            resposta = json.loads(view(request, primarykey=1).content)
        self.assertTrue(resposta["atualizado"])
        self.assertIn("não foi possível gerar", resposta["error"])
        email.assert_not_called()

    def test_lote_preserva_links_existentes_e_informa_falhas(self):
        existente = self.encontro(1, "https://example.com/manual")
        sem_link = self.encontro(2)
        falha = self.encontro(3)
        request = self.request({"gerar_meet": "sim", "link": "", "local": "Sala"})
        view = dinamicas_editar_edicao.__wrapped__.__wrapped__.__wrapped__
        with patch("professores.views.puxa_encontros", return_value={"encontros": [existente, sem_link, falha]}), \
             patch("professores.support.criar_reuniao_meet", side_effect=[(self.url, "evento"), (None, None)]) as criar:
            resposta = json.loads(view(request, edicao="2026.2").content)
        self.assertTrue(resposta["atualizado"])
        self.assertIn("3", resposta["error"])
        self.assertEqual(existente.link, "https://example.com/manual")
        self.assertEqual(sem_link.link, self.url)
        self.assertEqual(criar.call_count, 2)

    def test_fechar_modal_nao_modifica_mentorias_em_lote(self):
        view = dinamicas_editar_edicao.__wrapped__.__wrapped__.__wrapped__
        with patch("professores.views.puxa_encontros") as buscar:
            resposta = json.loads(view(self.request({"desbloquear": "true"}), edicao="2026.2").content)
        self.assertTrue(resposta["atualizado"])
        buscar.assert_not_called()

    def test_envio_separado_continua_gerando_meet_automaticamente(self):
        encontro = self.encontro()
        projeto = Mock(id=5, organizacao=SimpleNamespace(nome="Organização"), orientador=None)
        projeto.alocacao_set.exists.return_value = False
        projeto.get_titulo.return_value = "Projeto"
        encontro.get_projeto.return_value = projeto
        configuracao = SimpleNamespace(coordenacao=None)
        with patch("professores.support.get_object_or_404", return_value=configuracao), \
             patch("professores.support.gerar_meet_encontro", return_value=True) as gerar, \
             patch("professores.support._calendar_invite_encontro", return_value=None), \
             patch("professores.support.render_message", return_value="Mensagem"), \
             patch("professores.support.email", return_value=None) as email:
            self.assertIsNone(mensagem_convite_encontro(encontro, enviar=True))
            gerar.assert_called_once()
            self.assertEqual(email.call_count, 2)


class AvaliarEntregasTests(SimpleTestCase):
    def test_tipos_entregas_sao_unicos_e_ordenados_por_titulo(self):
        exame_z = Exame(pk=1, titulo="Zebra")
        exame_a = Exame(pk=2, titulo="alfa")
        exame_sem_titulo = Exame(pk=3, titulo=None)
        composicoes = [
            SimpleNamespace(exame=exame_z),
            SimpleNamespace(exame=exame_a),
            SimpleNamespace(exame=exame_z),
            SimpleNamespace(exame=None),
            SimpleNamespace(exame=exame_sem_titulo),
        ]
        request = RequestFactory().get("/")
        request.user = SimpleNamespace(
            is_authenticated=True, eh_admin=True, has_perms=lambda permissions: True,
        )
        configuracao = SimpleNamespace(ano=2026, semestre=1)

        with patch("professores.views.get_object_or_404", return_value=configuracao), \
             patch("professores.views.get_edicoes", return_value=(["2026.1"],)), \
             patch("professores.views.Composicao.objects.filter") as filtrar, \
             patch("professores.views.render") as render:
            filtrar.return_value.select_related.return_value = composicoes
            avaliar_entregas(request, prof_id="todos")

        filtrar.assert_called_once_with(entregavel=True)
        self.assertEqual(
            render.call_args.kwargs["context"]["tipos_entregas"],
            [exame_sem_titulo, exame_a, exame_z],
        )


class PendenciasProfessorTests(TestCase):
    def test_area_dos_professores_abre_sem_inicio_das_aulas(self):
        Configuracao.objects.create(ano=2027, semestre=1)
        Exame.objects.get_or_create(titulo="Relato Quinzenal")
        usuario = PFEUser.objects.create(
            username="orientador_sem_calendario", tipo_de_usuario=2, is_superuser=True,
        )
        professor = Professor.objects.create(user=usuario)
        projeto = Projeto.objects.create(
            orientador=professor, ano=2027, semestre=1, titulo_final="Projeto sem calendário",
        )
        self.client.force_login(usuario)

        resposta = self.client.get(reverse("professores"), {"dynamic": "true"})

        self.assertEqual(resposta.status_code, 200)
        pendencia = resposta.context["pendencias"]["planos_de_orientacao"]
        self.assertEqual(
            pendencia, {"cor": "b", "prazo": None, "itens": [str(projeto)], "atraso": 0},
        )


class BloqueiaAvaliacaoTests(SimpleTestCase):
    def test_sem_documento_antes_e_depois_do_prazo(self):
        documentos = Mock()
        documentos.first.return_value = None
        casos = [
            (date(2026, 11, 25), (False, False)),
            (date(2026, 11, 24), (True, True)),
        ]
        with patch("professores.support.datetime.datetime") as relogio:
            relogio.now.return_value = datetime(2026, 11, 25, 12)
            for prazo, esperado in casos:
                with self.subTest(prazo=prazo):
                    self.assertEqual(
                        bloqueia_avaliacao(documentos, SimpleNamespace(endDate=prazo)),
                        esperado,
                    )

    def test_documentos_entregues_mantem_regras_de_atraso(self):
        documentos = Mock()
        evento = SimpleNamespace(endDate=date(2026, 11, 24))
        casos = [
            (datetime(2026, 11, 24, 23), False, (False, False)),
            (datetime(2026, 11, 25, 8), False, (True, False)),
            (datetime(2026, 11, 25, 8), True, (False, False)),
        ]
        with patch("professores.support.datetime.datetime") as relogio:
            relogio.now.return_value = datetime(2026, 11, 25, 12)
            for data, tolerado, esperado in casos:
                with self.subTest(data=data, tolerado=tolerado):
                    documentos.first.return_value = SimpleNamespace(
                        data=data, atraso_tolerado=tolerado,
                    )
                    self.assertEqual(bloqueia_avaliacao(documentos, evento), esperado)


class ReenvioBancaMixin:
    def setUp(self):
        Configuracao.objects.create(ano=2026, semestre=2)
        self.avaliador = PFEUser.objects.create_user(username="avaliador")
        orientador = Professor.objects.create(user=self.avaliador)
        self.projeto = Projeto.objects.create(orientador=orientador)
        aluno = Aluno.objects.create(user=PFEUser.objects.create_user(username="aluno"))
        self.alocacao = Alocacao.objects.create(projeto=self.projeto, aluno=aluno)
        tipo = TipoEvento.objects.create(nome="Banca final", sigla="BF")
        self.banca = Banca.objects.create(
            projeto=self.projeto, tipo_evento=tipo, slug="banca",
            startDate=datetime.now() - timedelta(days=1), endDate=datetime.now(),
        )
        exame = Exame.objects.create(titulo="Banca Final", sigla="BF", grupo=True)
        self.exame_individual = Exame.objects.create(
            titulo="Banca Final Individual", sigla="BFI",
        )
        composicao = Composicao.objects.create(exame=exame, data_inicial=date(2020, 1, 1))
        individual = Composicao.objects.create(exame=self.exame_individual, data_inicial=date(2020, 1, 1))
        self.objetivo = ObjetivosDeAprendizagem.objects.create(titulo="Objetivo", ordem=1)
        Peso.objects.create(composicao=composicao, objetivo=self.objetivo, peso=14)
        Peso.objects.create(composicao=individual, objetivo=self.objetivo, peso=14)

    def requisicao(self, conceito):
        request = RequestFactory().post("/", {
            "avaliador": self.avaliador.pk,
            "objetivo.{}".format(self.objetivo.pk): "{}.B".format(self.objetivo.pk),
            "bindividual.{}.objetivo.{}".format(self.alocacao.pk, self.objetivo.pk): "{}.{}".format(self.objetivo.pk, conceito),
        })
        request.user = self.avaliador
        return request

    def enviar(self, conceito):
        request = self.requisicao(conceito)
        with patch("professores.views.render_message", return_value=""), \
             patch("professores.views.mensagem_orientador", return_value=""), \
             patch("professores.views.email"), \
             patch("professores.views.Projeto.get_titulo_org", return_value="Projeto"), \
             patch("professores.views.render", return_value=HttpResponse("ok")):
            return banca_avaliar(request, self.banca.slug)


class ReenvioBancaTests(ReenvioBancaMixin, TestCase):
    def test_reenvio_pela_url_e_abertura_da_tela_de_notas(self):
        self.projeto.ano = 2026
        self.projeto.semestre = 2
        self.projeto.save()
        self.avaliador.tipo_de_usuario = 4
        self.avaliador.is_superuser = True
        self.avaliador.save()
        self.client.force_login(self.avaliador)
        dados = {
            "avaliador": self.avaliador.pk,
            "objetivo.{}".format(self.objetivo.pk): "{}.B".format(self.objetivo.pk),
            "bindividual.{}.objetivo.{}".format(self.alocacao.pk, self.objetivo.pk): "{}.B".format(self.objetivo.pk),
        }
        with patch("professores.views.render_message", return_value=""), \
             patch("professores.views.mensagem_orientador", return_value=""), \
             patch("professores.views.email"), \
             patch("projetos.models.Projeto.get_titulo_org", return_value="Projeto"), \
             patch("projetos.models.Projeto.get_titulo", return_value="Projeto"), \
             patch("projetos.models.Projeto.organizacao", new_callable=PropertyMock, return_value=None):
            url = reverse("banca_avaliar", kwargs={"slug": self.banca.slug})
            self.assertEqual(self.client.post(url, dados).status_code, 200)
            self.assertEqual(self.client.post(url, dados).status_code, 200)
            resposta = self.client.get(reverse("edita_notas", kwargs={"primarykey": self.alocacao.pk}))

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(Avaliacao2.objects.filter(exame=self.exame_individual, alocacao=self.alocacao).count(), 1)
        self.assertEqual(Avaliacao_Velha.objects.filter(exame=self.exame_individual, alocacao=self.alocacao).count(), 1)

    def test_reenvio_arquiva_nota_individual_anterior(self):
        self.enviar("B")
        nota_original = Avaliacao2.objects.get(exame=self.exame_individual).nota
        self.enviar("C")

        atual = Avaliacao2.objects.get(exame=self.exame_individual, alocacao=self.alocacao)
        anterior = Avaliacao_Velha.objects.get(exame=self.exame_individual, alocacao=self.alocacao)
        self.assertEqual(anterior.nota, nota_original)
        self.assertNotEqual(atual.nota, nota_original)

    def test_arquiva_apenas_nota_individual_do_avaliador_e_objetivo(self):
        outro_avaliador = PFEUser.objects.create_user(username="outro")
        outra = Avaliacao2.objects.create(
            projeto=self.projeto, exame=self.exame_individual, alocacao=self.alocacao,
            avaliador=outro_avaliador, objetivo=self.objetivo, nota=9,
        )
        outro_objetivo = ObjetivosDeAprendizagem.objects.create(titulo="Outro objetivo", ordem=2)
        outra_nota = Avaliacao2.objects.create(
            projeto=self.projeto, exame=self.exame_individual, alocacao=self.alocacao,
            avaliador=self.avaliador, objetivo=outro_objetivo, nota=8,
        )
        self.enviar("B")
        self.enviar("B")
        self.assertTrue(Avaliacao2.objects.filter(pk=outra.pk, nota=9).exists())
        self.assertTrue(Avaliacao2.objects.filter(pk=outra_nota.pk, nota=8).exists())
        self.assertEqual(Avaliacao2.objects.filter(exame=self.exame_individual).count(), 3)

    def test_reenvio_arquiva_todas_as_notas_anteriores_do_mesmo_objetivo(self):
        self.enviar("B")
        Avaliacao2.objects.create(
            projeto=self.projeto, exame=self.exame_individual, alocacao=self.alocacao,
            avaliador=self.avaliador, objetivo=self.objetivo, nota=5,
        )
        self.enviar("C")
        self.assertEqual(Avaliacao2.objects.filter(exame=self.exame_individual).count(), 1)
        self.assertEqual(Avaliacao_Velha.objects.filter(exame=self.exame_individual).count(), 2)


class ReenvioBancaConcorrenteTests(ReenvioBancaMixin, TransactionTestCase):
    def test_envios_simultaneos_sao_serializados(self):
        primeiro_no_arquivamento = Event()
        liberar_primeiro = Event()
        segundo_iniciado = Event()
        segundo_no_arquivamento = Event()
        thread_state = local()

        def arquivar(*args, **kwargs):
            if thread_state.primeiro and not primeiro_no_arquivamento.is_set():
                primeiro_no_arquivamento.set()
                if not liberar_primeiro.wait(10):
                    raise TimeoutError("Primeiro envio não foi liberado")
            elif not thread_state.primeiro:
                segundo_no_arquivamento.set()
            return move_avaliacoes(*args, **kwargs)

        def enviar(primeiro):
            thread_state.primeiro = primeiro
            if not primeiro:
                segundo_iniciado.set()
            try:
                return banca_avaliar(self.requisicao("B"), self.banca.slug)
            finally:
                close_old_connections()

        with patch("professores.views.move_avaliacoes", side_effect=arquivar), \
             patch("professores.views.render_message", return_value=""), \
             patch("professores.views.mensagem_orientador", return_value=""), \
             patch("professores.views.email"), \
             patch("professores.views.Projeto.get_titulo_org", return_value="Projeto"), \
             patch("professores.views.render", return_value=HttpResponse("ok")), \
             ThreadPoolExecutor(max_workers=2) as executor:
            primeiro = executor.submit(enviar, True)
            try:
                self.assertTrue(primeiro_no_arquivamento.wait(10))
                segundo = executor.submit(enviar, False)
                self.assertTrue(segundo_iniciado.wait(10))
                self.assertFalse(segundo_no_arquivamento.wait(1))
            finally:
                liberar_primeiro.set()
            self.assertEqual(primeiro.result(timeout=10).status_code, 200)
            self.assertEqual(segundo.result(timeout=10).status_code, 200)

        self.assertEqual(Avaliacao2.objects.filter(exame=self.exame_individual).count(), 1)
        self.assertEqual(Avaliacao_Velha.objects.filter(exame=self.exame_individual).count(), 1)
