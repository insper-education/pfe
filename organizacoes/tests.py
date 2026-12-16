import datetime

from django.test import RequestFactory, TestCase
from django.urls import reverse

from administracao.models import TipoEvento
from organizacoes.views import organizacoes_projetos
from projetos.models import Anotacao, Evento, Organizacao, Projeto, Proposta, TipoRetorno
from users.models import PFEUser


class OrganizacoesProjetosTests(TestCase):
    def test_exibe_contatos_do_semestre_anterior_a_montagem(self):
        usuario = PFEUser.objects.create(username="admin_acompanhamento", tipo_de_usuario=4,
                                         is_superuser=True)
        organizacao = Organizacao.objects.create(nome="Organização de teste", sigla="TESTE")
        proposta = Proposta.objects.create(organizacao=organizacao, ano=2027, semestre=1)
        Projeto.objects.create(proposta=proposta, ano=2027, semestre=1)
        montagem, _ = TipoEvento.objects.get_or_create(sigla="RCMG",
                                                      defaults={"nome": "Montagem de grupos"})
        Evento.objects.create(tipo_evento=montagem, startDate=datetime.date(2026, 12, 18),
                              endDate=datetime.date(2026, 12, 18))
        contratacao = TipoRetorno.objects.create(nome="Contato de contratação", grupo_de_retorno=3)
        Anotacao.objects.create(organizacao=organizacao, autor=usuario, tipo_retorno=contratacao,
                                texto="Contato antes da montagem", momento=datetime.datetime(2026, 12, 10))
        Anotacao.objects.create(organizacao=organizacao, autor=usuario, tipo_retorno=contratacao,
                                texto="Contato de outro ciclo", momento=datetime.datetime(2026, 6, 30))

        request = RequestFactory().post(reverse("organizacoes_projetos"), {"edicao": "2027.1"})
        request.user = usuario
        resposta = organizacoes_projetos(request)

        self.assertContains(resposta, "Contato antes da montagem")
        self.assertContains(resposta, "10/12/26")
        self.assertContains(resposta, "01/07/2026")
        self.assertNotContains(resposta, "Contato de outro ciclo")
