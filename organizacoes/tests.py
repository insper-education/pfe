import datetime

from django.test import RequestFactory, TestCase
from django.urls import reverse

from administracao.models import TipoEvento
from organizacoes.views import organizacoes_projetos
from projetos.models import Anotacao, Evento, Organizacao, Projeto, Proposta, TipoRetorno
from users.models import PFEUser


class OrganizacoesProjetosTests(TestCase):
    def test_filtra_anotacoes_pelo_rcmg_e_exibe_ultimo_contato_do_historico(self):
        usuario = PFEUser.objects.create(username="admin_acompanhamento", tipo_de_usuario=4,
                                         is_superuser=True)
        organizacao = Organizacao.objects.create(nome="Organização de teste", sigla="TESTE")
        proposta = Proposta.objects.create(organizacao=organizacao, ano=2027, semestre=1)
        Projeto.objects.create(proposta=proposta, ano=2027, semestre=1)
        montagem, _ = TipoEvento.objects.get_or_create(sigla="RCMG",
                                                      defaults={"nome": "Montagem de grupos"})
        Evento.objects.create(tipo_evento=montagem, startDate=datetime.date(2026, 12, 17),
                              endDate=datetime.date(2026, 12, 18))
        contratacao = TipoRetorno.objects.create(nome="Contato de contratação", grupo_de_retorno=3)
        Anotacao.objects.create(organizacao=organizacao, autor=usuario, tipo_retorno=contratacao,
                                texto="Contato anterior à notificação", momento=datetime.datetime(2026, 12, 17))
        Anotacao.objects.create(organizacao=organizacao, autor=usuario, tipo_retorno=contratacao,
                                texto="Contato no dia da notificação", momento=datetime.datetime(2026, 12, 18))

        outra_organizacao = Organizacao.objects.create(nome="Organização com histórico antigo", sigla="ANTIGA")
        outra_proposta = Proposta.objects.create(organizacao=outra_organizacao, ano=2027, semestre=1)
        Projeto.objects.create(proposta=outra_proposta, ano=2027, semestre=1)
        Anotacao.objects.create(organizacao=outra_organizacao, autor=usuario, tipo_retorno=contratacao,
                                texto="Contato de outro ciclo", momento=datetime.datetime(2021, 6, 30))

        request = RequestFactory().post(reverse("organizacoes_projetos"), {"edicao": "2027.1"})
        request.user = usuario
        resposta = organizacoes_projetos(request)

        self.assertContains(resposta, "Contato no dia da notificação")
        self.assertContains(resposta, "18/12/2026")
        self.assertContains(resposta, '<td id="data{}">18/12/26</td>'.format(organizacao.pk), html=True)
        self.assertContains(resposta, '<td id="data{}">30/06/21</td>'.format(outra_organizacao.pk), html=True)
        self.assertNotContains(resposta, "Contato anterior à notificação")
        self.assertNotContains(resposta, "Contato de outro ciclo")
