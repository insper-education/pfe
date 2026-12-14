#!/usr/bin/env python
"""
Desenvolvido para o Projeto Final de Engenharia.

Autor: Luciano Pereira Soares <lpsoares@insper.edu.br>
Data: 15 de Maio de 2019
"""

import os
import datetime
import string
import random
import re
import json
from itertools import chain

from django.db import models
from django.db.models import Q
from django.conf import settings

from django.urls import reverse  # To generate URLS by reversing URL patterns
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from django.contrib import admin
from django.template.defaultfilters import slugify
from django.utils.encoding import force_text
from django.shortcuts import get_object_or_404

from .support import get_upload_path

from .tipos import TIPO_EVENTO

from academica.support_notas import converte_letra

from users.models import PFEUser, Alocacao

from academica.models import Composicao
from academica.support5 import filtra_composicoes

class Organizacao(models.Model):
    """Dados das organizações que propõe projetos."""

    nome = models.CharField("Nome Fantasia", max_length=100, unique=True,
                            help_text="Nome fantasia da organização parceira")
    
    sigla = models.CharField("Sigla", max_length=20, unique=True,
                             help_text="Sigla usada pela organização parceira")
    
    endereco = models.TextField("Endereço", max_length=200, null=True, blank=True,
                                help_text="Endereço da organização parceira")
    
    website = models.URLField("website", max_length=300, null=True, blank=True,
                              help_text="website da organização parceira")
    
    informacoes = models.TextField("Informações", max_length=1000, null=True, blank=True,
                                   help_text="Informações sobre a organização parceira")
    
    origem = models.TextField("Origem da abertura de contato", max_length=512, null=True, blank=True,
                              help_text="Origem da abertura de contato com a organização parceira")

    logotipo = models.ImageField("Logotipo", upload_to=get_upload_path, null=True, blank=True,
                                 help_text="Logotipo da organização parceira")
    
    cnpj = models.CharField("CNPJ", max_length=14, null=True, blank=True, 
                            help_text="Código de CNPJ da empresa")
    
    inscricao_estadual = models.CharField("Inscrição Estadual", max_length=15,
                                          null=True, blank=True,
                                          help_text="Código da inscrição estadual")
    
    razao_social = models.CharField("Razão Social", max_length=100, null=True, blank=True,
                                    help_text="Razão social da organização parceira")
    
    ramo_atividade = models.TextField("Ramo de Atividade", max_length=1000, null=True, blank=True,
                                      help_text="Ramo de atividade da organização parceira (registrado para CNPJ)")

    estrelas = models.PositiveSmallIntegerField(default=0, help_text="Interesse para o semestre")

    area_curso = models.ManyToManyField("operacional.Curso", blank=True,
                                        help_text="Curso que mais se identifica com a área da organização")
    
    segmento = models.ForeignKey("organizacoes.Segmento", null=True, blank=True,
                                 on_delete=models.SET_NULL, help_text="Segmento da organização parceira")

    chamar = models.BooleanField("Chamar", default=True, help_text="Se a organização deve ser relembrada para enviar propostas de projetos") # empresas que não retornam ou deram problemas não devem ser chamadas novamente

    class Meta:
        ordering = [ "nome",]
        verbose_name = "Organização"
        verbose_name_plural = "Organizações"

    def __str__(self):
        """Retorno padrão textual."""
        return self.nome

    def sigla_limpa(self):
        """Retorna o texto da sigla sem caracteres especiais ou espaço."""
        sigla = force_text(self.sigla).strip().replace(' ', '_')
        sigla = re.sub(r'(?u)[^-\w.]', '', sigla)
        return sigla


class Projeto(models.Model):
    """Dados dos projetos."""
    
    proposta = models.ForeignKey("Proposta", null=True, blank=True, on_delete=models.SET_NULL,
                                 help_text="Proposta original do projeto")
    
    titulo_final = models.CharField("Título Final", max_length=160, null=True,
                                    blank=True, help_text="Título Final do projeto")

    ano = models.PositiveIntegerField("Ano", null=True, blank=True,
                                      help_text="Ano que o projeto começa")

    semestre = models.PositiveIntegerField("Semestre", null=True, blank=True,
                                           help_text="Semestre que o projeto começa")

    ano_cancelado = models.PositiveIntegerField("Ano Cancelado", null=True, blank=True,
                                                help_text="Ano do projeto que foi cancelado")

    semestre_cancelado = models.PositiveIntegerField("Semestre Cancelado", null=True, blank=True,
                                                     help_text="Semestre do projeto que foi cancelado")

    orientador = models.ForeignKey("users.Professor", null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="professor_orientador",
                                   help_text="professor orientador do projeto")

    avancado = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL,
                                 help_text="projeto original em caso de avançado")

    time_misto = models.BooleanField("Time Misto", default=False,
                                     help_text="Caso o projeto conte com membros externos a instituição")

    horario_aulas = models.CharField("Horário de Aulas", max_length=32, null=True, blank=True,  # Domingo=0, Segunda=1,... # Primeiro horario do dia 0.
                                     default="[ [5,1] ]",
                                     help_text="Horário das aulas do grupo do projeto")

    # -- Preenchidos pelos estudantes durante o desenvolvimento do projeto -- #
    atualizacao_estudantes = models.DateTimeField("Atualização Estudantes", null=True, blank=True,
                                                  help_text="Data da última atualização dos dados do projeto pelos estudantes")

    resumo = models.TextField("Resumo", max_length=6000, null=True, blank=True,
                                 help_text="Resumo final para o projeto criado pelos estudantes")
    
    abstract = models.TextField("Abstract", max_length=6000, null=True, blank=True,
                                 help_text="Resumo final em inglês para o projeto criado pelos estudantes")
    
    palavras_chave = models.CharField("Palavras-chave", max_length=1000, null=True, blank=True,
                                 help_text="Palavras-chave para os documentos do projeto")
    # ------------------------------------------------------------------------- #

    # Parte dos documentos da pasta de projeto ------------------------------------ #
    
    site = models.CharField("site", max_length=300, null=True, blank=True,
                           help_text="site do projeto desenvolvido pelos estudantes")
    
    site_publico = models.BooleanField("Site Público", default=False,
                                     help_text="Se visivel por qualquer um")

    pastas_do_projeto = models.TextField("Pastas do Projeto", max_length=2000, null=True, blank=True,
                                help_text="Outras informações armazenadas externamente relavantes para o projeto")
    
    url_latex = models.URLField("URL do LaTeX", max_length=300, null=True, blank=True,
                                help_text="URL do projeto no overleaf ou outro editor de LaTeX online")
    
    url_time_github = models.URLField("URL do Time no Github", max_length=300, null=True, blank=True,
                                help_text="URL do time do projeto no Github")
    
    conta_aws = models.CharField("Conta AWS", max_length=300, null=True, blank=True,
                                help_text="Informações de conta AWS para o projeto")
    
    apontamento_llm = models.CharField("Chave LLM", max_length=600, null=True, blank=True,
                                help_text="Chave de acesso a LLM para o projeto")

    lista_equipamentos = models.TextField("Lista de Equipamentos", max_length=2000, null=True, blank=True,
                                help_text="Lista de equipamentos emprestados da instituição utilizados no projeto")
    
    lista_compras = models.TextField("Lista de Compras", max_length=2000, null=True, blank=True,
                                help_text="Lista de compras encaminhadas e realizadas para o projeto")

    # -------------------------- Fim da Pasta de Projeto -------------------------- #

    # Funcionalidade de Grupo para o orientador do projeto
    funcionalidade_grupo = models.ForeignKey("estudantes.FuncionalidadeGrupo", null=True, blank=True, on_delete=models.SET_NULL,
                                                       help_text="Resultados da Funcionalidade de Grupo para o orientador do projeto")


    class Meta:
        ordering = [ "ano", "semestre", "proposta__organizacao" ]  # Não mudar a ordem
        permissions = (("altera_empresa", "Empresa altera valores"),
                       ("altera_professor", "Professor altera valores"), )

    @property
    def procura_de_alunos(self):
        """Retorna só 4."""
        return 4  # REFAZER (OU ABANDONAR DE VEZ)

    def get_absolute_url(self):
        """Returns the url to access a particular instance of MyModelName."""
        return reverse("projeto-detail", args=[str(self.id)])

    @property
    def get_edicao(self):
        """Retorna o período de realização do projeto."""
        if self.ano==0 and self.semestre==0:
            return f"Cancelado {self.ano_cancelado}.{self.semestre_cancelado}"
        if self.ano and self.semestre:
            return str(self.ano)+"."+str(self.semestre)
        return "SEM PERÍODO DEFINIDO"
    
    def get_pasta(self):
        """Retorna se há algo nos documentos da pasta de projeto."""
        campos = ['site', 'pastas_do_projeto', 'url_latex', 'url_time_github',
                'conta_aws', 'apontamento_llm', 'lista_equipamentos', 'lista_compras']
        return any(getattr(self, campo) for campo in campos)

    def get_titulo(self):
        """Caso tenha titulo atualizado, retorna esse, senão retorna o original e único."""
        if self.titulo_final:
            return self.titulo_final
        if not self.proposta or not self.proposta.titulo:
            return "PROBLEMA NA IDENTIFICAÇÃO DO TÍTULO DO PROJETO"
        return self.proposta.titulo
    
    def get_titulo_org(self):
        """Retorna o título original da proposta com organização."""
        organizacao = self.organizacao
        org = organizacao.sigla if organizacao and organizacao.sigla else "ORG. NÃO DEFINIDA"
        return "[" + org + "] " + self.get_titulo()

    def get_titulo_org_periodo(self):
        """Retorna o título original da proposta com a organização e o período de realização."""
        return self.get_titulo_org() + " (" + self.get_edicao + ")"

    def get_titulo_periodo(self):
        """Retorna o título original da proposta com o período de realização."""
        return self.get_titulo() + " (" + self.get_edicao + ")"

    def get_titulo_org_periodo_seguro(self):
        return re.sub(r"\W+", "", self.get_titulo_org_periodo().replace(' ', '_'))

    @property
    def organizacao(self):
        """Retorna a organização que foi definida na proposta."""
        return self.proposta.organizacao if self.proposta else None

    def __str__(self):
        """Retorno padrão textual."""
        return self.get_titulo_org_periodo()

    def tem_relatos(self):
        """Retorna todos os possiveis relatos quinzenais para o projeto."""
        return Evento.get_eventos(sigla="RQ", ano=self.ano, semestre=self.semestre)
    
    def periodo(self):
        configuracao = get_object_or_404(Configuracao)
        if self.ano >= configuracao.ano:
            return {"pt": "Atuais", "en": "Current"}
        if self.ano == configuracao.ano and self.semestre >= configuracao.semestre:
            return {"pt": "Atuais", "en": "Current"}
        return {"pt": "Anteriores", "en": "Previous"}
            
    def get_site(self):
        site_root = settings.MEDIA_ROOT + "/" + get_upload_path(self, "") + "pagina/"
        if os.path.exists(site_root):
            return "/sites/"+str(self.id)+"/"
        return None
    
    # Retorna os coorientadores do projeto
    @property
    def get_coorientadores_ids(self):
        return Coorientador.objects.filter(projeto=self).values_list("usuario", flat=True)
    
    def get_banca_final(self):
        banca = Banca.objects.filter(projeto=self, tipo_evento__sigla="BF").last()
        return banca
    
    def get_documentos(self):  # Alguns documentos de interesse dos alunos
        tipos_documentos_siglas = ["APE", "COP", "CC", "COE", "RFA", "RFR", "RFG", "RIG", "RPR", "RPU", "VP", "RAO", "RAMBI", "RAMBF"]
        return Documento.objects.filter(projeto=self, tipo_documento__sigla__in=tipos_documentos_siglas).order_by("tipo_documento", "-data")

    def get_alocacoes(self, externos=True):
        """Retorna todas as alocações do projeto."""
        if externos:
            return Alocacao.objects.filter(projeto=self)
        return Alocacao.objects.filter(projeto=self, aluno__externo__isnull=True)

class PropostaContato(models.Model):
    """Relacionamento entre Proposta e Contato."""

    proposta = models.ForeignKey("Proposta", on_delete=models.CASCADE)
    contato = models.ForeignKey("users.Contato", on_delete=models.CASCADE)

    class Meta:
        verbose_name = "Proposta Contato"
        verbose_name_plural = "Propostas Contatos"

    def __str__(self):
        """Retorno padrão textual."""
        return self.proposta.titulo + " >>> " + self.contato.nome
        
        
class Proposta(models.Model):
    """Dados da Proposta de Projeto."""

    slug = models.SlugField("slug", unique=True, max_length=64, null=True, blank=True,
                            help_text="Slug para o endereço da proposta")

    nome = models.CharField("Nome", max_length=127,
                            help_text="Nome(s) de quem submeteu o projeto")

    email = models.CharField("e-mail", max_length=80, null=True, blank=True,
                             help_text="e-mail(s) de quem está dando o Feedback")

    website = models.URLField("website", max_length=300, null=True, blank=True,
                              help_text="website da organização")

    nome_organizacao = models.CharField("Organização", max_length=120, null=True, blank=True,
                                        help_text="Nome da Organização/Empresa")
    
    endereco = models.TextField("Endereço", max_length=400, null=True, blank=True,
                                help_text="Endereço da Instituição")

    # O campo contatos_tecnicos será mantido para compatibilidade com versões anteriores
    contatos_tecnicos = models.TextField("Contatos Técnicos", max_length=400, null=True, blank=True,
                                         help_text="Contatos Técnicos")
    contatos_administrativos = models.TextField("Contatos Administrativos", max_length=400, null=True, blank=True,
                                                help_text="Contatos Administrativos")

    contatos = models.ManyToManyField("users.Contato", blank=True, help_text="Contatos associados à proposta", through="PropostaContato")

    descricao_organizacao = models.TextField("Descrição da Organização", max_length=3000,
                                             null=True, blank=True,
                                             help_text="Descrição da Organização")

    departamento = models.TextField("Descrição do Depart.", max_length=3000, null=True, blank=True,
                                    help_text="Descrição do departamento que propôs o projeto")

    titulo = models.CharField("Título", max_length=160,
                              help_text="Título Provisório do projeto")

    descricao = models.TextField("Descrição", max_length=3000,
                                 help_text="Descricao da Proposta de Projeto")

    expectativas = models.TextField("Expectativas", max_length=3000,
                                    help_text="Expectativas em relação ao projeto")

    recursos = models.TextField("Recursos", max_length=1000, null=True, blank=True,
                                help_text="Recursos a serem disponibilizados para estudantes")

    observacoes = models.TextField("Outras Observações", max_length=3000, null=True, blank=True,
                                   help_text="Outras Observações")

    anexo = models.FileField("Anexo", upload_to=get_upload_path, null=True, blank=True,
                             help_text="Documento Anexo")


    # O principal interesse da empresa com o projeto é:
    TIPO_INTERESSE = (
        (10, 
         "Aprimorar o entendimento de uma tecnologia/solução com foco no médio prazo, sem interesse a curto prazo.",
         "Enhance the understanding of a technology/solution with a focus on the medium term, without short-term interest.",
         ),
        (20, 
         "Realizar uma prova de conceito, podendo finalizar o desenvolvimento internamente dependendo do resultado.",
         "Conduct a proof of concept, with the possibility of completing the development internally depending on the results.",
         ),
        (30, 
         "Iniciar o desenvolvimento de um projeto que, potencialmente, será continuado internamente no curto prazo.",
         "Initiate the development of a project that could potentially be continued internally in the short term.",
         ),
        (40, 
         "Identificar talentos, com intenção de contratá-los para continuar esse ou outros projetos internamente.",
         "Identify talent with the intention of hiring them to continue this or other projects internally.",
         ),
        (50, 
         "Mentorar estudantes para que empreendam com um produto ou tecnologia da empresa, podendo estabelecer uma parceria ou contrato de fornecimento caso seja criada uma startup a partir desse projeto.",
         "Mentor students to encourage them to undertake a venture with a product or technology from the company, with the possibility of establishing a partnership or supply contract if a startup emerges from this project.",
         ),
    )
    aprimorar = models.BooleanField(default=False, help_text=TIPO_INTERESSE[0][1])
    realizar = models.BooleanField(default=False, help_text=TIPO_INTERESSE[1][1])
    iniciar = models.BooleanField(default=False, help_text=TIPO_INTERESSE[2][1])
    identificar = models.BooleanField(default=False, help_text=TIPO_INTERESSE[3][1])
    mentorar = models.BooleanField(default=False, help_text=TIPO_INTERESSE[4][1])
    
    internacional = models.BooleanField("Internacional", default=False,
                                        help_text="Caso a proposta venha de um parceiro internacional, o que afeta a lingua de comunicação do projeto")

    intercambio = models.BooleanField("Intercâmbio", default=False,
                                        help_text="Caso a proposta venha de um intercâmbio")

    empreendendo = models.BooleanField("Empreendendo", default=False,
                                        help_text="Proposta de grupo de estudantes regulares empreendendo em próprio projeto")

    # Preenchidos automaticamente
    ano = models.PositiveIntegerField("Ano",
                                      validators=[MinValueValidator(2018), MaxValueValidator(3018)],
                                      help_text="Ano que o projeto começa")
    semestre = models.PositiveIntegerField("Semestre",
                                           validators=[MinValueValidator(1), MaxValueValidator(2)],
                                           help_text="Semestre que o projeto começa")

    organizacao = models.ForeignKey(Organizacao, on_delete=models.SET_NULL, null=True, blank=True,
                                    help_text="Organização parceira que propôs projeto")

    disponivel = models.BooleanField("Disponível", default=False,
                                     help_text="Se projeto está atualmente disponível para estudantes")

    autorizado = models.ForeignKey("users.PFEUser", null=True, blank=True,
                                   on_delete=models.SET_NULL, help_text="Quem autorizou a ser publicado para estudantes",)
    
    anotacoes = models.TextField("Anotações Internas", max_length=2000, null=True, blank=True,
                                    help_text="Anotações internas do revisor sobre a proposta de projeto")

    perfil1 = models.ManyToManyField("operacional.Curso", help_text="Perfil de curso desejado para estudante", related_name="perfil1", blank=True)
    perfil2 = models.ManyToManyField("operacional.Curso", help_text="Perfil de curso desejado para estudante", related_name="perfil2", blank=True)
    perfil3 = models.ManyToManyField("operacional.Curso", help_text="Perfil de curso desejado para estudante", related_name="perfil3", blank=True)
    perfil4 = models.ManyToManyField("operacional.Curso", help_text="Perfil de curso desejado para estudante", related_name="perfil4", blank=True)

    data = models.DateTimeField(default=datetime.datetime.now,
                                help_text="Data e hora da criação da proposta de projeto")

    colaboracao = models.ForeignKey(Organizacao, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="colaboracao",
                                    help_text="Organização colaborando para a proposta de projeto")


    # Conformidade de Proposta
    CONFORMIDADES = {
        "habilidades": {
            "pt": "A proposta de projeto requer conhecimentos e habilidades adquiridos em anos anteriores dos curso de graduação?",
            "en": "Does the project proposal require knowledge and skills acquired from previous years of undergrad course work?",
            },
        "design": {
            "pt": "A proposta do projeto exige que os alunos apliquem um processo sistemático de projeto em tecnologia para um sistema, componente ou processo para atender às necessidades desejadas?",
            "en": "Does the project proposal require students to apply a systematic technical design process for a system, component, or process to meet desired needs?",
            },
        "realistico": {
            "pt": "A proposta do projeto representa uma experiência do mundo real ou da indústria real que é solicitada formalmente por uma organização externa?",
            "en": "Does the project proposal represent a have a real-world or real-industry experience that are formally requested by an external organization?",
            },
        "normas": {
            "pt": "A proposta do projeto tem oportunidade de incorporar normas técnicas apropriadas que podem ser referenciados posteriormente nos relatórios do projeto?",
            "en": "Does the project proposal have opportunity to incorporates appropriate technical standards that can be further referenced in the project reports?",
            },
        "restricoes": {
            "pt": "A proposta do projeto possui um desafio de design que incorpora várias restrições realistas, como econômica, ambiental, social, política, ética, saúde e segurança, capacidade de fabricação e/ou sustentabilidade?",
            "en": "Does the project proposal design challenge incorporate multiple realistic constraints, such as economic, environmental, social, political, ethical, health and safety, manufacturability, and/or sustainability?",
            },
        "experimentacao": {
            "pt": "A proposta do projeto requer experimentação e habilidades práticas?",
            "en": "Does the project proposal require experimentation and hands-on skills?",
            },
        "equipe": {
            "pt": "A proposta do projeto permite o trabalho em equipe entre estudantes de um ou mais cursos de graduação?",
            "en": "Does the project proposal allow teamwork among students in one or more undegrad programs?",
            },
        "duracao": {
            "pt": "A proposta do projeto possui uma complexidade adequada a um semestre letivo (cerca de 4,5 meses)?",
            "en": "Does the project proposal complexity is appropriate to one academic semester (around 4.5 months)?",
            },
        "carga": {
            "pt": "A proposta do projeto é de complexidade suficiente para permitir que cada membro da equipe contribua com cerca de 360 horas entre aula, laboratório, reuniões e fora do horário de aula?",
            "en": "Does the project proposal is sufficient complexity to allow each team member to contribute about 360 hours among class, laboratory, meetings, and outside class time?",
            },
        "mensuravel": {
            "pt": "A proposta do projeto tem objetivos concretos e mensuráveis?",
            "en": "Does the project proposal have concrete and measurable goals?",
            },
    }

    habilidades = models.BooleanField(default=False, help_text=CONFORMIDADES["habilidades"]["pt"])
    design = models.BooleanField(default=False, help_text=CONFORMIDADES["design"]["pt"])
    realistico = models.BooleanField(default=False, help_text=CONFORMIDADES["realistico"]["pt"])
    normas = models.BooleanField(default=False, help_text=CONFORMIDADES["normas"]["pt"])
    restricoes = models.BooleanField(default=False, help_text=CONFORMIDADES["restricoes"]["pt"])
    experimentacao = models.BooleanField(default=False, help_text=CONFORMIDADES["experimentacao"]["pt"])
    equipe = models.BooleanField(default=False, help_text=CONFORMIDADES["equipe"]["pt"])
    duracao = models.BooleanField(default=False, help_text=CONFORMIDADES["duracao"]["pt"])
    carga = models.BooleanField(default=False, help_text=CONFORMIDADES["carga"]["pt"])
    mensuravel = models.BooleanField(default=False, help_text=CONFORMIDADES["mensuravel"]["pt"])
    
    class Meta:
        ordering = [ "ano", "semestre", "organizacao__sigla" ]
        verbose_name = "Proposta"
        verbose_name_plural = "Propostas"

    def perfis(self):
        perfis = [getattr(self, f"perfil{i}") for i in range(1, 5)]
        return perfis
    
    @property
    def get_edicao(self):
        if self.ano and self.semestre:
            return str(self.ano)+"."+str(self.semestre)
        return "SEM PERÍODO DEFINIDO"

    def get_titulo(self):
        """Caso tenha titulo, senão retorna mensagem de erro."""
        if not self.titulo:
            return "PROBLEMA NA IDENTIFICAÇÃO DO TÍTULO DA PROPOSTA"
        return self.titulo
    
    def get_titulo_org(self):
        """Retorna o título original da proposta com organização."""
        if self.organizacao and self.organizacao.sigla:
            org = self.organizacao.sigla
        elif self.nome_organizacao:
            org = self.nome_organizacao
        else:
            org = "ORG. NÃO DEFINIDA"
        return "[" + org + "] " + self.get_titulo()

    def get_titulo_org_periodo(self):
        """Retorna o título original da proposta."""
        return self.get_titulo_org() + " (" + self.get_edicao + ")"

    def get_titulo_org_periodo_seguro(self):
        return re.sub(r"\W+", "", self.get_titulo_org_periodo().replace(' ', '_'))

    def __str__(self):
        """Retorno padrão textual."""
        return self.get_titulo_org_periodo()

    # pylint: disable=arguments-differ
    def save(self, *args, **kwargs):
        if (not self.id) or (not self.slug):
            senha = ''.join(random.SystemRandom().\
                                   choice(string.ascii_uppercase + string.digits) for _ in range(6))
            self.slug = slugify(str(self.ano)+"-"+str(self.semestre)+"-"+self.titulo[:50]+"-"+senha)

        super(Proposta, self).save(*args, **kwargs)

    def get_absolute_url(self):
        """Caminho para editar uma proposta."""
        return reverse("proposta_editar", kwargs={"slug": self.slug})

    def get_interesses(self):
        interesses = [
            ["aprimorar", Proposta.TIPO_INTERESSE[0], self.aprimorar],
            ["realizar", Proposta.TIPO_INTERESSE[1], self.realizar],
            ["iniciar", Proposta.TIPO_INTERESSE[2], self.iniciar],
            ["identificar", Proposta.TIPO_INTERESSE[3], self.identificar],
            ["mentorar", Proposta.TIPO_INTERESSE[4], self.mentorar],
        ]
        return interesses
    
    def get_interesses_selecionados(self):
        interesses = []
        if self.aprimorar: interesses += [["aprimorar", Proposta.TIPO_INTERESSE[0], self.aprimorar]]
        if self.realizar: interesses += [["realizar", Proposta.TIPO_INTERESSE[1], self.realizar]]
        if self.iniciar: interesses += [["iniciar", Proposta.TIPO_INTERESSE[2], self.iniciar]]
        if self.identificar: interesses += [["identificar", Proposta.TIPO_INTERESSE[3], self.identificar]]
        if self.mentorar: interesses += [["mentorar", Proposta.TIPO_INTERESSE[4], self.mentorar]]
        return interesses

    @property
    def get_edicao(self):
        if self.ano and self.semestre:
            return str(self.ano)+"."+str(self.semestre)
        return "ERRO AO IDENTIFICAR PERÍODO"

    def get_anexo(self):
        """Nome do arquivo do anexo."""
        return self.anexo.name.split('/')[-1]

    def get_anexo(self):
        """Nome do arquivo do anexo."""
        return self.anexo.name.split('/')[-1]
    
    def cursos(self):
        """Retorna os cursos que estão associados a proposta."""
        combined = chain(
            self.perfil1.all(),
            self.perfil2.all(),
            self.perfil3.all(),
            self.perfil4.all()
        )
        return list(set(combined))        


class Configuracao(models.Model):
    """Armazena os dados básicos de funcionamento do sistema."""

    ano = models.PositiveIntegerField("Ano", validators=[MinValueValidator(2018), MaxValueValidator(3018)],
                                      help_text="Ano de operação do sistema")
    
    semestre = models.PositiveIntegerField("Semestre", validators=[MinValueValidator(1), MaxValueValidator(2)],
                                           help_text="Semestre de operação do sistema")

    recipient_reembolso = models.CharField(max_length=127, blank=True,
                                           help_text="Separar lista por ponto e virgula")

    min_props = models.PositiveIntegerField("Mínimo de Propostas para Estudantes Selecionarem", default=5,
                                            help_text="Quantidade mínima de propostas a serem selecionas pelos estudantes")
    
    maxMB_filesize = models.PositiveIntegerField("Tamanho máximo de arquivo", default=2000,
                                                 help_text="Tamanho máximo de arquivo em MB")

    coordenacao = models.ForeignKey("users.Administrador", null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="coordenacao",
                                    help_text="responsável pela coordenação do Capstone")
    
    operacao = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="operacao",
                                 help_text="responsável pela operação do Capstone")

    tecnico = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="tecnico",
                                 help_text="responsável pela parte técnica do Capstone")
    
    contatos = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="contatos",
                                 help_text="responsável pelos contatos com empresas e organizações")

    prof_auxiliar = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="prof_auxiliar",
                                 help_text="professor auxiliar do Capstone")

    lingua = models.CharField(max_length=2, blank=True, default="pt",
                              help_text="Língua deafult do sistema")

    prazo_avaliar = models.PositiveIntegerField("Prazo para avaliar", default=10,
                                                help_text="Prazo máximo para orientadores avaliarem entregas")
    
    prazo_avaliar_banca = models.PositiveIntegerField("Prazo para banca", default=30,
                                                      help_text="Prazo máximo para membros de uma banca colocarem suas avaliações")
    
    periodo_relato = models.PositiveIntegerField("Período Relato Quinzenal", default=10,
                                                 help_text="Período para Relato Quinzenal ser preenchido antes do prazo")

    estudates_por_grupo = models.PositiveIntegerField("Estudantes por Grupo", default=4,
                                                      help_text="Quantidade padrão de estudantes por grupo de projeto")

    limite_salas_bancas = models.PositiveIntegerField("Limite de Salas para Bancas", default=2,
                                                      help_text="Limite de Salas para Bancas Simultâneas")
    
    cotacao_dolar = models.DecimalField("Cotação do Dólar", max_digits=5, decimal_places=2, default=1.0,
                                        help_text="Cotação do Dólar para conversão de valores")

    permite_agendar_mentorias = models.BooleanField(default=True, help_text="Permite agendar mentorias")

    bloq_agend_ment = models.PositiveIntegerField("Dias para Bloquear Agendamento de Mentorias", default=0,
                                                  help_text="Dias para Bloquear Agendamento de Mentorias")

    ###----------------------Mensagens----------------------###
    msg_email_automatico = models.TextField("Mensagem de Envio Automático", max_length=1000, null=True, blank=True,
                                   help_text="Mensagem de Envio Automático de e-mail")
    ###-----------------------------------------------------###


    class Meta:
        verbose_name = "Configuração"
        verbose_name_plural = "Configurações"
    
    def periodo(self):
        return str(self.ano) + '.' + str(self.semestre)
    
    def proximo_periodo(self):
        if self.semestre == 1:
            semestre = 2
            ano = self.ano
        else:
            ano = self.ano + 1
            semestre = 1

        return str(ano) + '.' + str(semestre)

class ConfiguracaoAdmin(admin.ModelAdmin):
    """Usado para configurar a classe Configuracao."""

    def has_add_permission(self, request):
        # se já existe uma entrada não é possível adicionar outra.
        count = Configuracao.objects.all().count()
        if count == 0:
            return True
        return False


class Disciplina(models.Model):
    """Disciplinas que os alunos podem cursar."""

    nome = models.CharField(max_length=100, help_text="nome")

    def __str__(self):
        """Retorno padrão textual."""
        return self.nome


class Cursada(models.Model):
    """Relacionamento entre um aluno e uma disciplina cursada por ele."""

    disciplina = models.ForeignKey(Disciplina, null=True, blank=True, on_delete=models.SET_NULL,
                                   help_text="disciplina cursada pelo estudante")
    
    aluno = models.ForeignKey("users.Aluno", null=True, blank=True, on_delete=models.SET_NULL,
                              help_text="estudante que cursou a disciplina")
    
    nota = models.PositiveSmallIntegerField(validators=[MaxValueValidator(10)],
                                            help_text="nota obtida pelo estudante na disciplina")

    class Meta:
        """Classe Meta."""
        ordering = ["nota"]

    def __str__(self):
        """Retorno padrão textual."""
        return self.aluno.user.username+" >>> "+self.disciplina.nome


class Recomendada(models.Model):
    """Disciplinas recomendadas que um aluno ja tenha cursado para fazer o projeto."""

    disciplina = models.ForeignKey(Disciplina, null=True, on_delete=models.SET_NULL,
                                   help_text="disciplina recomendada para o projeto")
    proposta = models.ForeignKey(Proposta, null=True, on_delete=models.SET_NULL,
                                 help_text="proposta que recomenda a disciplina")

    def __str__(self):
        """Retorno padrão textual."""
        titulo = "???"
        if self.proposta:
            titulo = self.proposta.titulo
        nome = "???"
        if self.disciplina:
            nome = self.disciplina.nome
        return titulo + " >>> " + nome



class Cerimonia(models.Model):
    """Eventos da Cerimônia de Encerramento (ou outras)."""

    atividade = models.CharField(max_length=200, blank=True,
                                 help_text="nome da atividade do evento (abertura, coffee break, etc.)")
    
    location = models.CharField(blank=True, null=True, max_length=80,
                                help_text="Onde ocorrerá o evento")
    
    startDateTime = models.DateTimeField(default=datetime.datetime.today, blank=True,
                                 help_text="Inicio do Evento")

    endDateTime = models.DateTimeField(default=datetime.datetime.today, blank=True,
                                   help_text="Fim do Evento")

    TIPO_PARTICIPACAO = (
        (0, "", ""),
        (10, "Mediador", "Moderator"),
        (20, "Panelista", "Panelist"),
        (30, "Palestrante", "Speaker"),
    )
    tipo_participacao = models.IntegerField(choices=[subl[:2] for subl in TIPO_PARTICIPACAO],
                                               null=True, blank=True, default=0)

    descricao = models.CharField(max_length=512, blank=True,
                                 help_text="Descrição do evento")
    
    responsavel = models.ForeignKey("users.PFEUser", null=True, blank=True,
                                   on_delete=models.SET_NULL,
                                   help_text="Responsável pelo evento, por exemplo panelista")

    class Meta:
        ordering = ["startDateTime", "endDateTime"]


class Evento(models.Model):
    """Eventos para a agenda."""

    location = models.CharField(blank=True, null=True, max_length=80,
                                help_text="Onde ocorrerá o evento")
    
    startDate = models.DateField(default=datetime.date.today, blank=True,
                                 help_text="Inicio do Evento")
    
    endDate = models.DateField(default=datetime.date.today, blank=True,
                               help_text="Fim do Evento")

    tipo_evento = models.ForeignKey("administracao.TipoEvento", null=True, blank=True, on_delete=models.SET_NULL,
                                      help_text="Tipo de evento")

    atividade = models.CharField(max_length=200, blank=True,
                                 help_text="nome da atividade do evento")

    observacao = models.CharField(max_length=160, blank=True,
                                  help_text="Qualquer observação relavante")
    
    descricao = models.CharField(max_length=512, blank=True,
                                 help_text="Descrição do evento")
    
    responsavel = models.ForeignKey("users.PFEUser", null=True, blank=True,
                                   on_delete=models.SET_NULL,
                                   help_text="Responsável pelo evento, por exemplo professor que ministrou a aula")

    documento = models.ForeignKey("projetos.Documento", null=True, blank=True, on_delete=models.SET_NULL,
                                  help_text="Material do evento, em caso de aulas, os slides da aula")

    documento2 = models.ForeignKey("projetos.Documento", null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name="documento2",
                                  help_text="Material axuliar do evento, em caso de aulas, os slides da aula")

    ## Só usado para aulas
    questao_problema_desafio = models.CharField(max_length=512, blank=True,
                                                help_text="Questão / Problema / Desafio")  # Usado para dados das aulas no Blackboard
    
    evidencias_de_aprendizado = models.CharField(max_length=512, blank=True,
                                                 help_text="Evidências de Aprendizado")  # Usado para dados das aulas no Blackboard

    tipo_documento = models.ForeignKey("documentos.TipoDocumento", null=True, blank=True, on_delete=models.SET_NULL,
                                       help_text="Tipo de documento para entrega de atividade em aula")

    link_ativ = models.URLField("Link da Atividade", max_length=300, null=True, blank=True,
                                help_text="Link da Atividade em aula")

    prazo_entrega_atividade_dias = models.PositiveIntegerField("Prazo de Entrega da Atividade (dias)", default=0,
                                           help_text="Prazo de entrega da atividade em dias, caso seja uma atividade em aula")

    def get_title(self):
        """Retorna em string o nome do evento."""
        if self.tipo_evento:
            return self.tipo_evento.nome
        if self.atividade:
            return self.atividade
        return self.descricao
        
  
    def get_color(self):
        """Retorna uma cor característica do evento para desenhar no calendário."""
        if self.tipo_evento:
            return "#"+self.tipo_evento.cor
        return "#808080"

    def get_semester(self):
        """Retorna o semestre do evento."""
        return 1 if self.startDate.month <= 6 else 2

    def get_data(self, final=False):
        """Retorna a data do evento."""
        if final:
            return self.endDate
        return self.startDate

    def em_prazo(self):
        """Se ainda em prazo."""
        return datetime.date.today() <= self.endDate
    
    def data_inicio_aval(self):
        """Data para avaliação de relatórios de bancas é especial. (para professores avaliarem)"""
        # NÃO SEI SE FOI UMA BOA IDEIA ESPERAR COMEÇAR A BANCA PARA AVALIAR O RELATÓRIO
        # # (22, "Entrega do Relatório Intermediário (Grupo e Individual)", "#008080"),
        # # (23, "Entrega do Relatório Final (Grupo e Individual)", "#00FFFF"),
        # # (14, "Bancas Intermediárias", "#EE82EE"),
        # # (15, "Bancas Finais", "#FFFF00"),
        # if self.tipo_evento.sigla in ["ERI", "ERF"]:
        #     if self.tipo_evento.sigla == "ERI":
        #         evento = Evento.objects.filter(tipo_evento__sigla="BI", startDate__gt=self.endDate).order_by("startDate").first()
        #         return evento.startDate if evento else None
        #     else: # 23
        #         evento = Evento.objects.filter(tipo_evento__sigla="BF", startDate__gt=self.endDate).order_by("startDate").first()
        #         return evento.startDate if evento else None
        return self.startDate

    def data_aval(self):
        """Data para avaliação de relatórios de bancas é especial. (para professores avaliarem)"""
        # (22, "Entrega do Relatório Intermediário (Grupo e Individual)", "#008080"),
        # (23, "Entrega do Relatório Final (Grupo e Individual)", "#00FFFF"),
        # (14, "Bancas Intermediárias", "#EE82EE"),
        # (15, "Bancas Finais", "#FFFF00"),
        if self.tipo_evento and self.tipo_evento.sigla in ["ERI", "ERF"]:
            if self.tipo_evento.sigla == "ERI":
                evento = Evento.objects.filter(tipo_evento__sigla="BI", startDate__gt=self.endDate).order_by("startDate").first()
                return evento.endDate if evento else None
            else: # 23 "ERF"
                evento = Evento.objects.filter(tipo_evento__sigla="BF", startDate__gt=self.endDate).order_by("startDate").first()
                return evento.endDate if evento else None
        return self.endDate

    def __str__(self):
        """Retorno padrão textual."""
        texto = self.get_title()
        if self.startDate:
            texto += ": " + self.startDate.strftime("%d/%m/%Y")
        return texto

    def periodo(self):
        configuracao = get_object_or_404(Configuracao)
        if self.startDate.year >= configuracao.ano:
            if configuracao.semestre == 1 and self.startDate.month < 7:
                return {"pt": "Atuais", "en": "Current"}
            if configuracao.semestre == 2 and self.startDate.month > 7:
                return {"pt": "Atuais", "en": "Current"}
        return {"pt": "Anteriores", "en": "Previous"}
    
    def documentos(self):
        """Retorna os documentos do evento."""
        return [self.documento, self.documento2]

    @staticmethod
    def get_evento(sigla=None, tipo=None, nome=None, configuracao=None, ano=None, semestre=None):
        """Retorna o último evento do ano/semestre conforme tipo de evento."""
        try:
            if ano is None and semestre is None and configuracao is not None:
                return Evento.get_eventos(sigla=sigla, tipo=tipo, nome=nome, configuracao=configuracao).last()
            else:
                ano_int = int(ano) if ano is not None else None
                if ano_int and ano_int > 0:
                    return Evento.get_eventos(sigla=sigla, tipo=tipo, nome=nome, configuracao=configuracao, ano=ano_int, semestre=semestre).last()

        except (TypeError, ValueError):
            pass
        return None

    @staticmethod
    def get_eventos(sigla=None, tipo=None, nome=None, configuracao=None, ano=None, semestre=None, ate=None):
        """Retorna todos os eventos de um ano e semestre conforme tipo de evento selecionado."""

        if configuracao:
            ano = configuracao.ano
            semestre = configuracao.semestre
        elif ano and semestre:
            try:
                ano = int(ano)
                semestre = int(semestre)
            except ValueError:
                raise ValidationError("<h2>Erro com ano e/ou semestre!</h2>")
        else:
            configuracao = get_object_or_404(Configuracao)
            ano = configuracao.ano
            semestre = configuracao.semestre

        if semestre == 1:
            eventos = Evento.objects.filter(startDate__year=ano, startDate__month__lt=7)
        else:
            eventos = Evento.objects.filter(startDate__year=ano, startDate__month__gte=7)

        if ate: # Até que dia
            eventos = eventos.filter(startDate__lte=ate)

        if sigla:
            eventos = eventos.filter(tipo_evento__sigla=sigla)
        elif tipo:
            eventos = eventos.filter(tipo_evento=tipo)
        elif nome:
            eventos = eventos.filter(tipo_evento__nome=nome)
        
        return eventos.order_by("endDate", "startDate")
            
    class Meta:
        ordering = ["startDate"]


class Banca(models.Model):
    """Bancas de Avaliação."""

    projeto = models.ForeignKey(Projeto, null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="projeto")

    alocacao = models.ForeignKey("users.Alocacao", null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="alocação do estudante (para bancas de probation que são individuais)")

    slug = models.SlugField("slug", unique=True, max_length=64, null=True, blank=True,
                            help_text="Slug para o endereço da banca")

    location = models.CharField(null=True, blank=True, max_length=124,
                                help_text="sala em que vai ocorrer banca")
    
    startDate = models.DateTimeField(default=datetime.datetime.now, null=True, blank=True,
                                     help_text="Inicio da Banca")
    
    endDate = models.DateTimeField(default=datetime.datetime.now, null=True, blank=True,
                                   help_text="Fim da Banca")
    
    membro1 = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="membro1", help_text="membro da banca")
    membro2 = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="membro2", help_text="membro da banca")
    membro3 = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="membro3", help_text="membro da banca")

    link = models.CharField(max_length=512, blank=True,
                            help_text="Link para transmissão pela internet se houver")

    tipo_evento = models.ForeignKey("administracao.TipoEvento", null=True, blank=True, on_delete=models.SET_NULL,
                                   help_text="Tipo de evento para a banca")

    data_marcacao = models.DateField(default=datetime.date.today, blank=True,
                                     help_text="Data em que a banca foi marcada")

    observacoes = models.TextField("Observações", max_length=2000, null=True, blank=True,
                                   help_text="Observações sobre a banca")


    ### Dados para integração com calendário (iCal, Google Calendar, etc.) ###
    calendar_uid = models.CharField(max_length=255, null=True, blank=True, help_text="UID persistente para convites de calendário")
    calendar_sequence = models.PositiveIntegerField(default=0, help_text="Sequência de atualização do convite de calendário")
    calendar_last_sent_at = models.DateTimeField(null=True, blank=True, help_text="Data e hora do último envio de convite")
    calendar_last_method = models.CharField(max_length=10, null=True, blank=True, help_text="Último método do convite enviado (REQUEST/CANCEL)")
    ### ------------------------------------------------------------------ ###

    class Meta:
        ordering = ["startDate"]

    def get_sigla(self):
        """Retorna a sigla do tipo de banca."""
        if self.tipo_evento:
            return self.tipo_evento.sigla
        return None

    @property
    def sigla(self):
        """Retorna a sigla do tipo de banca."""
        return self.get_sigla()

    def __str__(self):
        """Retorno padrão textual."""
        texto = "Banca " + self.get_tipo() + ": "
        if self.alocacao:
            texto += "(" + self.alocacao.aluno.user.get_full_name() + ") "
        projeto = self.get_projeto()
        if projeto:
            if projeto.organizacao and projeto.organizacao.sigla:
                texto += "[" + projeto.organizacao.sigla + "] " 
            texto += projeto.get_titulo()
        else:
            texto += "PROJETO NÃO DEFINIDO"
        return texto

    # pylint: disable=arguments-differ
    def save(self, *args, **kwargs):
        if not self.id:
            senha = ''.join(random.SystemRandom().\
                                   choice(string.ascii_uppercase + string.digits) for _ in range(6))

            ano = self.startDate.strftime("%y")
            mes = int(self.startDate.strftime("%m"))
            semestre = "2" if mes > 7 else "1"
            self.slug = slugify(ano+semestre+str(self.tipo_evento.sigla)+senha)

        super(Banca, self).save(*args, **kwargs)

    def get_absolute_url(self):
        """Caminho para avaliar uma banca."""
        return reverse("banca_avaliar", kwargs={"slug": self.slug})


    def membros_partic(self):
        """Retorna os membros participando da banca (exclui o orientador se for o caso)."""
        selecao = [ m for m in [self.membro1, self.membro2, self.membro3] if m is not None]
        return selecao
    
    def membros(self):
        """Retorna os membros da banca."""
        selecao = []
        if self.tipo_evento and self.tipo_evento.sigla in ["BI", "BF"]: # Banca Final ou Intermediária também precisam da avaliação do orientador
            if self.projeto.orientador:
                selecao += [self.projeto.orientador.user]
        selecao += self.membros_partic()
        return selecao

    def get_tipo(self):
        """Retorna o tipo da banca."""
        if self.tipo_evento:
            return self.tipo_evento.nome
        return None
    
    def get_sigla(self):
        """Retorna a sigla do tipo de banca."""
        if self.tipo_evento:
            return self.tipo_evento.sigla
        if self.tipo_evento:
            return self.tipo_evento.sigla
        return None
    
    @property
    def periodo(self):
        if datetime.datetime.now() < self.startDate + datetime.timedelta(days=30):
            return {"pt": "Atuais", "en": "Current"}
        return {"pt": "Anteriores", "en": "Previous"}

    def get_observacoes_estudantes(self):
        """Retorna as observações dos estudantes."""
        if self.alocacao:  # Não estão sendo preenchidas as observações para estudantes de bancas de probation
            return Observacao.objects.filter(alocacao=self.alocacao, observacoes_estudantes__isnull=False, exame__sigla=self.tipo_evento.sigla)
        return Observacao.objects.filter(projeto=self.projeto, observacoes_estudantes__isnull=False, exame__sigla=self.tipo_evento.sigla)
    
    def get_anotacoes_estudantes(self, avaliador):
        """Retorna as anotações dos estudantes."""
        if self.tipo_evento.sigla == "BI":
            return Documento.objects.filter(projeto=self.projeto, tipo_documento__sigla="RAMBI", usuario=avaliador).order_by("data")
        elif self.tipo_evento.sigla == "BF":
            return Documento.objects.filter(projeto=self.projeto, tipo_documento__sigla="RAMBF", usuario=avaliador).order_by("data")
        return Documento.objects.none()
    
    def get_observacoes_anotacoes_estudantes(self):
        """Retorna as observações e anotações dos estudantes."""
        observacoes = self.get_observacoes_estudantes()
        dados = []
        for obs in observacoes:
            anotacoes = self.get_anotacoes_estudantes(obs.avaliador)
            dados.append({
                "observacoes": obs,
                "anotacoes": anotacoes,
            })
        return dados

    def get_avaliacoes_bancas(self):
        """Retorna as avaliações da banca (com algumas condições)."""
        prazo_horas = 24  # prazo para publicar as notas depois que todos avaliaram
        if self.tipo_evento.sigla == "F":
            prazo_horas = 24*14
        elif self.tipo_evento.sigla == "P":
            prazo_horas = 48
        
        avaliacoes = Avaliacao2.objects.filter(projeto=self.projeto, exame__sigla=self.tipo_evento.sigla)

        now = datetime.datetime.now()
        checa_banca = True

        # Evento de encerramento
        if self.alocacao is None:  # Não é banca de probation
            evento = Evento.get_evento(sigla="EE", ano=self.projeto.ano, semestre=self.projeto.semestre)                
            if evento and now.date() > evento.endDate:  # Após o evento de encerramento liberar todas as notas
                checa_banca = False

        # Verifica se todos avaliaram a pelo menos 24 horas atrás
        if checa_banca:

            for membro in self.membros():
                avaliacao = avaliacoes.filter(avaliador=membro).last()
                if not avaliacao:
                    return None
                if now - avaliacao.momento < datetime.timedelta(hours=prazo_horas):
                    return None
        
        objetivos = {}
        nota = 0
        peso = 0
        pesos = {}
        for avaliacao in avaliacoes:
            if (avaliacao.nota is not None) and (avaliacao.peso is not None):
                if avaliacao.objetivo in objetivos:
                    objetivos[avaliacao.objetivo] += avaliacao.nota
                    pesos[avaliacao.objetivo] += 1
                else:
                    objetivos[avaliacao.objetivo] = avaliacao.nota
                    pesos[avaliacao.objetivo] = 1
                nota += float(avaliacao.nota) * float(avaliacao.peso)
                peso += float(avaliacao.peso)

        for objetivo in objetivos:
            objetivos[objetivo] = (objetivos[objetivo]/pesos[objetivo], converte_letra(objetivos[objetivo]/pesos[objetivo]))

        avaliacao = {}
        avaliacao["objetivos"] = objetivos
        avaliacao["nota"] = nota/peso if peso > 0 else 0
        avaliacao["peso"] = peso

        return avaliacao
    
    def get_cor(self):
        return f"#{self.tipo_evento.cor}"

    def get_avaliadores(self, avaliadores={}):
        composicao = Composicao.objects.filter(exame__sigla=self.sigla, data_inicial__lte=self.startDate).order_by("-data_inicial").first()
        objetivos = composicao.pesos.all()
        projeto = self.get_projeto()
        sigla=self.tipo_evento.sigla

        for objetivo in objetivos:
        
            if self.alocacao:  # Probation
                avaliacoes = Avaliacao2.objects.filter(alocacao=self.alocacao, objetivo=objetivo, exame__sigla=sigla).order_by("avaliador", "-momento")
            else:
                avaliacoes = Avaliacao2.objects.filter(projeto=projeto, objetivo=objetivo, exame__sigla=sigla).order_by("avaliador", "-momento")

            for aval_banca in avaliacoes:
                if aval_banca.avaliador not in avaliadores:
                    avaliadores[aval_banca.avaliador] = {}
                if objetivo not in avaliadores[aval_banca.avaliador]:
                    avaliadores[aval_banca.avaliador][objetivo] = aval_banca
                    avaliadores[aval_banca.avaliador]["momento"] = aval_banca.momento

        # Para BI/BF, agrega também os conceitos individuais por alocação.
        if (not self.alocacao) and sigla in ["BI", "BF"]:
            if sigla == "BI":
                sigla_individual = "BII"
            elif sigla == "BF":
                sigla_individual = "BFI"

            avaliacoes_individuais = Avaliacao2.objects.filter(
                projeto=projeto,
                exame__sigla=sigla_individual,
                alocacao__isnull=False,
                objetivo__isnull=False,
            ).order_by("avaliador", "alocacao", "objetivo", "-momento")

            for aval_ind in avaliacoes_individuais:
                if aval_ind.avaliador not in avaliadores:
                    avaliadores[aval_ind.avaliador] = {}

                if "avaliacoes_individuais" not in avaliadores[aval_ind.avaliador]:
                    avaliadores[aval_ind.avaliador]["avaliacoes_individuais"] = {}

                por_alocacao = avaliadores[aval_ind.avaliador]["avaliacoes_individuais"]
                if aval_ind.alocacao not in por_alocacao:
                    por_alocacao[aval_ind.alocacao] = {}

                # Mantém a avaliação mais recente por objetivo/alocação.
                if aval_ind.objetivo not in por_alocacao[aval_ind.alocacao]:
                    por_alocacao[aval_ind.alocacao][aval_ind.objetivo] = aval_ind
        
        if self.alocacao:
            observacoes = Observacao.objects.filter(alocacao=self.alocacao, exame__sigla=sigla).order_by("avaliador", "-momento")
        else:
            observacoes = Observacao.objects.filter(projeto=projeto, exame__sigla=sigla).order_by("avaliador", "-momento")

        for observacao in observacoes:
            if observacao.avaliador not in avaliadores:
                avaliadores[observacao.avaliador] = {}
            avaliadores[observacao.avaliador]["observacoes_estudantes"] = observacao.observacoes_estudantes
            avaliadores[observacao.avaliador]["observacoes_orientador"] = observacao.observacoes_orientador
            avaliadores[observacao.avaliador]["observacoes_anotacoes"] = self.get_anotacoes_estudantes(observacao.avaliador)
            
        return avaliadores
    
    def get_avaliadores_todos(self):
        """Retorna todos os avaliadores, mesmo que não tenham avaliado ainda."""
        avaliadores = {}
        membros = self.membros()
        for membro in membros:
            avaliadores[membro] = {}
        return self.get_avaliadores(avaliadores=avaliadores)


    def get_projeto(self):
        """Retorna o projeto da banca."""
        if self.alocacao:
            return self.alocacao.projeto
        if self.projeto:
            return self.projeto
        return None
    
    @staticmethod
    def get_bancas_com_membro(membro, siglas=("BI", "BF", "P", "F")):
        """Retorna as bancas que o membro participa (ou é orientador)."""
        bancas = (Banca.objects.filter(membro1=membro) |
                  Banca.objects.filter(membro2=membro) |
                  Banca.objects.filter(membro3=membro)).filter(tipo_evento__sigla__in=siglas)

        if membro.eh_prof_a:
            # Orientador é automaticamente membro de banca final e intermediária
            if "BI" in siglas:
                bancas = bancas | Banca.objects.filter(projeto__orientador=membro.professor, tipo_evento__sigla="BI")
            if "BF" in siglas:
                bancas = bancas | Banca.objects.filter(projeto__orientador=membro.professor, tipo_evento__sigla="BF")

        return bancas


    def get_recomendacao_destaque(self):
        """Retorna a recomendação de destaque para o projeto da banca."""
        if self:
            if self.projeto and self.projeto.ano >= 2025:
                sb, tb = "", False
                if self:
                    observacoes = Observacao.objects.filter(projeto=self.projeto, exame__sigla=self.tipo_evento.sigla)
                    tb = len(self.membros()) != len(observacoes)
                    sb = " ".join(["&#x1F44D;" if o.destaque else "&#x1F44E;" for o in observacoes])
                    tudo_destaque = all([o.destaque for o in observacoes])
                return {"destaque_texto": sb, "destaque_incompleta": tb, "tudo_destaque": tudo_destaque}

            elif self.projeto and self.projeto.ano >= 2023:
                if self.tipo_evento.sigla == "BI":
                    return {"destaque_texto": "media BI e RIG >= 8"}
                else:
                    return {"destaque_texto": "media BF e RFG >= 8"}

            else:
                if self.tipo_evento.sigla == "BI":
                    return {"destaque_texto": "media BI e RIG >= 7"}
                else:
                    return {"destaque_texto": "media BF e RFG >= 7"}

        return None     


class Participante(models.Model):
    """ Base abstrata para participantes em reuniões e encontros."""

    participante = models.ForeignKey("users.PFEUser", on_delete=models.CASCADE, related_name="%(class)s_participante")

    TIPO_PARTICIPANTE = (
        (0, "Não Convocado", "Not Invited", "#808080"),
        (1, "Presente", "Present", "#28a745"),
        (2, "Faltou", "Absent", "#dc3545"),
        (3, "Falta Justificada", "Excused", "#e6a000"),
        (4, "Convidado", "Invited", "#007bff"),
    )

    situacao = models.PositiveSmallIntegerField(choices=[subl[:2] for subl in TIPO_PARTICIPANTE], null=True, blank=True,
                                                    help_text="Situação do participante.")

    class Meta:
        abstract = True

    @classmethod
    def get_situacao_info(cls, situacao):
        num = situacao if situacao is not None else 0
        return {"pt": cls.TIPO_PARTICIPANTE[num][1], "en": cls.TIPO_PARTICIPANTE[num][2], "cor": cls.TIPO_PARTICIPANTE[num][3]}
    
    @property
    def situacao_display(self):
        return self.get_situacao_info(self.situacao)

    def __str__(self):
        return self.participante.get_full_name()

class ReuniaoParticipante(Participante):
    """Relacionamento entre Reunião e Participante."""
    reuniao = models.ForeignKey("Reuniao", on_delete=models.CASCADE, related_name="participantes_reuniao")
    class Meta:
        verbose_name = "Reunião Participante"
        verbose_name_plural = "Reuniões Participantes"

    def __str__(self):
        """Retorno padrão textual."""
        titulo = self.reuniao.titulo if self.reuniao and self.reuniao.titulo else "Reunião sem título"
        return f"{titulo} >>> {self.participante.get_full_name()}"

class EncontroParticipante(Participante):
    """Relacionamento entre Encontro e Participante."""
    encontro = models.ForeignKey("Encontro", on_delete=models.CASCADE, related_name="participantes_encontro")

    class Meta:
        verbose_name = "Encontro Participante"
        verbose_name_plural = "Encontros Participantes"

    def __str__(self):
        """Retorno padrão textual."""
        projeto = getattr(self.encontro, "projeto", None)
        titulo = projeto.get_titulo_org() if projeto else "Encontro sem projeto"
        return f"{titulo} >>> {self.participante.get_full_name()}"


class TematicaEncontro(models.Model):
    """Temáticas para encontros (dinâmicas de grupo)."""

    nome = models.CharField(max_length=64, help_text="nome da temática")

    nome_en = models.CharField(max_length=64, help_text="nome da temática em inglês", null=True, blank=True)

    sigla = models.CharField(max_length=4, help_text="sigla da temática", null=True, blank=True, unique=True)

    visibilidade = models.BooleanField(default=True, help_text="Se a temática está visível para seleção")

    def __str__(self):
        return self.nome
    class Meta:
        verbose_name = "Temática de Encontro"
        verbose_name_plural = "Temáticas de Encontros"
        ordering = ["nome"]

class Encontro(models.Model):
    """Encontros (para dinâmicas de grupos)."""

    projeto = models.ForeignKey(Projeto, null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="projeto")

    alocacao = models.ForeignKey("users.Alocacao", null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="alocação do estudante (para mentorias individuais)")

    tematica = models.ForeignKey("TematicaEncontro", null=True, blank=True, on_delete=models.SET_NULL,
                                  help_text="Tema da dinâmica", default=None)

    location = models.CharField(blank=True, max_length=280,
                                help_text="sala em que vai ocorrer a dinâmica")

    link = models.CharField(max_length=512, blank=True, null=True,
                                help_text="Link para video-conferência se houver")
    
    startDate = models.DateTimeField(default=datetime.datetime.now,
                                     help_text="Inicio da Dinâmica")
    
    endDate = models.DateTimeField(default=datetime.datetime.now,
                                   help_text="Fim da Dinâmica")
    
    facilitador = models.ForeignKey("users.PFEUser", null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="facilitador",
                                    help_text="facilitador da dinâmica")
    
    observacoes_orientador = models.TextField(max_length=5000, null=True, blank=True,
                                   help_text="Observações a serem compartilhadas somente com o orientador do projeto")

    observacoes_estudantes = models.TextField(max_length=5000, null=True, blank=True,
                                   help_text="Observações a serem compartilhadas com os estudantes do projeto")

    anexo_estudantes = models.ForeignKey("projetos.Documento", null=True, blank=True, on_delete=models.SET_NULL,
                                         related_name="anexo_estudantes",
                                         help_text="Anexo a ser compartilhado com os estudantes do projeto")

    anexo_orientador = models.ForeignKey("projetos.Documento", null=True, blank=True, on_delete=models.SET_NULL,
                                         related_name="anexo_orientador",
                                         help_text="Anexo a ser compartilhado com o orientador do projeto")

    participantes = models.ManyToManyField("users.PFEUser", verbose_name="Participantes", blank=True, help_text="Participantes do encontro", through="EncontroParticipante")

    bloqueado = models.BooleanField(default=False)

    ### Dados para integração com calendário (iCal, Google Calendar, etc.) ###
    calendar_uid = models.CharField(max_length=255, null=True, blank=True, help_text="UID persistente para convites de calendário")
    calendar_sequence = models.PositiveIntegerField(default=0, help_text="Sequência de atualização do convite de calendário")
    calendar_last_sent_at = models.DateTimeField(null=True, blank=True, help_text="Data e hora do último envio de convite")
    calendar_last_method = models.CharField(max_length=10, null=True, blank=True, help_text="Último método do convite enviado (REQUEST/CANCEL)")
    ### ------------------------------------------------------------------ ###

    def hora_fim(self):
        """Mostra só a hora final do encontro."""
        return self.endDate.strftime("%H:%M")
    hora_fim.short_description = "Hora Fim"

    # def url_location(self):
    #     """Checa se link."""
    #     if self.location[:4] == "http":
    #         return True
    #     return False
    
    def periodo(self):
        configuracao = get_object_or_404(Configuracao)
        if self.startDate.year >= configuracao.ano:
            if configuracao.semestre == 1 and self.startDate.month < 7:
                return {"pt": "Atuais", "en": "Current"}
            if configuracao.semestre == 2 and self.startDate.month > 7:
                return {"pt": "Atuais", "en": "Current"}
        return {"pt": "Anteriores", "en": "Previous"}
    
    def get_projeto(self):
        """Retorna o projeto do encontro."""
        return self.projeto

    def __str__(self):
        return "Encontro/Mentoria: " + \
               (f" [{self.tematica.nome}] " if self.tematica else "") + \
               self.startDate.strftime('%d/%m/%Y %H:%M') + \
               (f" - {self.facilitador.get_full_name()}" if self.facilitador else "")
    

    def get_data(self):
        """Retorna a data do encontro/mentoria."""
        return self.startDate
    
    def get_title(self):
        """Retorna o título do encontro/mentoria."""
        texto = "Encontro/Mentoria"
        if self.tematica:
            return f"{texto} - {self.tematica}"
        return f"{texto} Sem Tema"

    def get_alocacoes(self):
        """Retorna as alocações do encontro."""
        if self.alocacao:
            return [self.alocacao]
        elif self.projeto:
            return self.projeto.get_alocacoes()
        return []    
        

    class Meta:
        verbose_name = "Encontro/Mentoria"
        verbose_name_plural = "Encontros/Mentorias"
        ordering = ["-startDate", "facilitador__first_name", "facilitador__last_name"]


class TipoRetorno(models.Model):
    """Tipos de retorno de comunicações com as organizações parceiras."""

    nome = models.CharField(max_length=64, help_text="nome do tipo de retorno")

    descricao = models.CharField(max_length=512, blank=True, help_text="descrição do tipo de retorno")

    cor = models.CharField(max_length=6, default="FFFFFF", help_text="cor do tipo de retorno")

    GRUPO_DE_RETORNO = ( # não mudar a ordem dos números
        (1, "Prospecção"),
        (2, "Retorno"),
        (3, "Contratação"),
        (4, "Relatório"),
        (5, "outros"),
    )

    grupo_de_retorno = models.PositiveSmallIntegerField(choices=GRUPO_DE_RETORNO, default=0)

    def __str__(self):
        return self.nome

    class Meta:
        verbose_name = "Tipo de Retorno"
        verbose_name_plural = "Tipos de Retorno"
        ordering = ["-grupo_de_retorno", "nome"]

class Anotacao(models.Model):
    """Anotacoes de comunicações com as organizações pareceiras."""

    momento = models.DateTimeField(default=datetime.datetime.now, blank=True,
                                   help_text="Data e hora da comunicação") # hora ordena para dia
    
    organizacao = models.ForeignKey(Organizacao, null=True, blank=True, on_delete=models.SET_NULL,
                                    help_text="Organização parceira")
    
    autor = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="professor_orientador", help_text="quem fez a anotação")
    
    texto = models.TextField(max_length=2000, help_text="Anotação")

    tipo_retorno = models.ForeignKey(TipoRetorno, null=True, blank=True, on_delete=models.SET_NULL,
                                    help_text="Tipo de retorno")

    def __str__(self):
        return str(self.momento)

    class Meta:
        verbose_name = "Anotação"
        verbose_name_plural = "Anotações"


class Documento(models.Model):
    """Documentos em geral."""

    organizacao = models.ForeignKey(Organizacao, null=True, blank=True, on_delete=models.SET_NULL,
                                    help_text="Organização referente o documento")
    
    usuario = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="Usuário do documento")
    
    projeto = models.ForeignKey(Projeto, null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="Documento do Projeto")
    
    documento = models.FileField(null=True, blank=True, max_length=256,
                                 upload_to=get_upload_path,
                                 help_text="Link para o arquivo no servidor")
    
    link = models.URLField("link", max_length=320, null=True, blank=True,
                           help_text="Link do documento na internets")
    
    anotacao = models.CharField(null=True, blank=True, max_length=256,
                                help_text="Qualquer anotação sobre o documento em questão")
    
    data = models.DateTimeField(null=True, blank=True,
                            help_text="Data e hora do documento")
    
    tipo_documento = models.ForeignKey("documentos.TipoDocumento", null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="Tipo de documento")
    
    confidencial = models.BooleanField(default=True, help_text="Documento confidêncial")

    LINGUA_DO_DOCUMENTO = ( # não mudar a ordem dos números
        (0, "Português"),
        (1, "Inglês"),
    )

    lingua_do_documento = models.PositiveSmallIntegerField(choices=LINGUA_DO_DOCUMENTO, default=0)

    atraso_tolerado = models.BooleanField(default=False, help_text="Se o documento é tolerado mesmo que entregue atrasado")

    def __str__(self):
        texto = ""
        texto += str(self.tipo_documento) + " "
        if self.data:
            texto += " [" + str(self.data) + "]"
        if self.anotacao:
            texto += " ("+str(self.anotacao)+")"
        return texto
    
    def filename(self):
        if self.documento:
            return os.path.basename(self.documento.name)
        else:
            return self.link
    
    def extensao(self):
        return os.path.splitext(self.filename())[1][1:].upper()
    
    # Nome da língua do documento
    def lingua(self):
        return self.LINGUA_DO_DOCUMENTO[self.lingua_do_documento][1]
    
    # Somente a sigla da língua
    def lng(self):
        if self.lingua_do_documento == 1:
            return "en"
        return "pt"

    def validate_unique(self, exclude=None):
        super().validate_unique(exclude=exclude)

        document_name = self.documento.name if self.documento else None
        if not document_name:
            return

        duplicate_queryset = Documento.objects.filter(documento=document_name)
        if self.pk:
            duplicate_queryset = duplicate_queryset.exclude(pk=self.pk)

        if duplicate_queryset.exists():
            raise ValidationError({
                "documento": "Já existe outro Documento usando este mesmo arquivo no servidor.",
            })

    # Remove o arquivo apontado pelo documento se o documento for deletado
    def delete(self, using=None, keep_parents=False):
        self.documento.delete()
        super().delete()

    def atrasado(self):
        """Checa se o documento está atrasado (após a data do evento relacionado)."""
        if self.projeto and self.projeto.ano > 0:
            composicoes = filtra_composicoes(Composicao.objects.all(), ano=self.projeto.ano, semestre=self.projeto.semestre)
            composicao = composicoes.filter(tipo_documento=self.tipo_documento).last()
            if composicao:
                evento = Evento.get_evento(ano=self.projeto.ano, semestre=self.projeto.semestre, tipo=composicao.tipo_evento)
                if evento and self.data and self.data.date() > evento.endDate:
                    return True
        return False

    class Meta:
        ordering = ["-data"]  # NÃO MUDAR
        constraints = [   # Isso evita que haja dois documentos diferentes apontando para o mesmo arquivo no servidor, mas permite que haja documentos sem arquivo (link ou documento em branco)
            models.UniqueConstraint(
                fields=["documento"],
                condition=Q(documento__isnull=False) & ~Q(documento=""),
                name="unique_documento_non_empty_path",
            ),
        ]


class Banco(models.Model):
    """Lista dos Bancos Existentes no Brasil."""

    nome = models.CharField(max_length=50, help_text="nome do banco")
    
    codigo = models.PositiveSmallIntegerField(validators=[MaxValueValidator(999)],
                                              help_text="código do banco")

    def __str__(self):
        return str(self.nome)


class Reembolso(models.Model):
    """Armazena os reembolsos pedidos."""

    usuario = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="usuário pedindo reembolso")
    
    banco = models.ForeignKey(Banco, null=True, on_delete=models.SET_NULL,
                              help_text="banco a se fazer o reembolso")
    
    agencia = models.CharField(max_length=6, null=True, blank=True,
                               help_text="agência no banco")
    
    conta = models.CharField(max_length=16, null=True, blank=True,
                             help_text="conta no banco")
    
    descricao = models.TextField(max_length=2000,
                                 help_text="desrição do pedido de reembolso")
    
    valor = models.DecimalField(max_digits=5, decimal_places=2,
                                help_text="valor a ser reembolsado")
    
    data = models.DateTimeField(default=datetime.datetime.now,
                                help_text="data e hora da criação do pedido de reembolso")
    
    nota = models.FileField(upload_to=get_upload_path, null=True, blank=True,
                            help_text="Nota(s) Fiscal(is)")

    def __str__(self):
        return str(str(self.usuario)+str(self.data))


class Aviso(models.Model):
    """Avisos para a Coordenação do Capstone."""

    titulo = models.CharField(max_length=120, null=True, blank=True,
                              help_text="Título do Aviso")
    
    tipo_evento = models.ForeignKey("administracao.TipoEvento", null=True, blank=True, on_delete=models.SET_NULL,
                                    help_text="Tipo de evento")

    delta = models.SmallIntegerField(default=0,
                                     help_text="dias passados do evento definido")
    
    # Usado para definir se o delta é em relação ao início ou fim do evento
    delta_fim = models.BooleanField(default=False, help_text="Se o delta é em relação ao fim do evento")

    mensagem = models.TextField(max_length=4096, null=True, blank=True,
                                help_text="mensagem a ser enviar no texto")
    
    datas_realizado = models.TextField(max_length=4096, default="[]",
                                      help_text="Datas de quando o evento foi realizado")
    

    # Quem deve receber o aviso (REPETIDO EM TIPO DE EVENTO)
    coordenacao = \
        models.BooleanField(default=True, help_text="Para coordenação do Capstone")
    operacional = \
        models.BooleanField(default=False, help_text="Para equipe operacional do Capstone")
    comite = \
        models.BooleanField(default=False, help_text="Para os membros do comitê do Capstone")
    todos_alunos = \
        models.BooleanField(default=False, help_text="Para todos os estudantes do semestre")
    todos_orientadores = \
        models.BooleanField(default=False, help_text="Para todos os orientadores do semestre")
    contatos_nas_organizacoes = \
        models.BooleanField(default=False, help_text="Para contatos nas organizações parceiras")

    def get_evento(self):
        """Retorna em string o nome do evento."""
        if self.tipo_evento:
            return self.tipo_evento.nome
        return "Sem evento"
    
    def get_evento_curto(self, lingua="pt"):
        """Retorna em string cortada."""
        if self.tipo_evento:
            return self.tipo_evento.nome[:20] + "..." if len(self.tipo_evento.nome) > 20 else self.tipo_evento.nome 
        return "Sem evento"
    
    def get_evento_curto_en(self):
        """Retorna em string cortada em inglês."""
        if self.tipo_evento:
            return self.tipo_evento.nome_en[:20] + "..." if len(self.tipo_evento.nome_en) > 20 else self.tipo_evento.nome_en
        return "No event"

    def __str__(self):
        return str(self.titulo)



class Entidade(models.Model):
    """Todas as entidades estudantis do Insper."""

    nome = models.CharField(max_length=100,
                            help_text="nome da entidade estudantil")

    def __str__(self):
        return self.nome



class Acompanhamento(models.Model):
    """Acompanhamento das organizacoes parceiras."""

    data = models.DateField(default=datetime.date.today, blank=True,
                            help_text="Data da Resposta")
    
    autor = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                              help_text="quem enviou a observação de acompanhamento")
    
    texto = models.TextField(max_length=1000, help_text="Feedback Outros")

    def __str__(self):
        return str(self.data)



class Feedback(models.Model):
    """Feedback das organizacoes parceiras."""

    data = models.DateField(default=datetime.date.today, blank=True,
                            help_text="Data do Feedback")
    
    nome = models.CharField(max_length=120, null=True, blank=True,
                            help_text="Nome de quem está dando o Feedback")
    
    email = models.EmailField(max_length=80, null=True, blank=True,
                              help_text="e-mail de quem está dando o Feedback")
    

    empresa = models.CharField(max_length=120, null=True, blank=True,
                               help_text="Empresa de quem está dando o Feedback")
    

    tecnico = models.TextField(max_length=1000, null=True, blank=True,
                               help_text="Feedback sobre a competência Técnica dos estudantes no projeto")
    comunicacao = models.TextField(max_length=1000, null=True, blank=True,
                                   help_text="Feedback sobre a competência de Comunicação dos estudantes no projeto")
    organizacao = models.TextField(max_length=1000, null=True, blank=True,
                                   help_text="Feedback sobre a competência de Organização dos estudantes no projeto")
    outros = models.TextField(max_length=1000, null=True, blank=True,
                              help_text="Feedback sobre a outras competência e pontos dos estudantes no projeto")

    nps = models.PositiveIntegerField("NPS", null=True, blank=True,
                                      validators=[MinValueValidator(0), MaxValueValidator(10)],
                                      help_text="Valor Net Promoter Score")

    def __str__(self):
        return str(self.data)



class FeedbackEstudante(models.Model):
    """Feedback dos estudantes."""

    momento = models.DateTimeField(default=datetime.datetime.now, blank=True,
                                help_text="Data e hora do feedback")

    estudante = models.ForeignKey("users.Aluno", null=True, blank=True, on_delete=models.SET_NULL,
                              help_text="estudante que fez o feedback")

    projeto = models.ForeignKey(Projeto, null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="projeto que estava no feedback")

    TIPO_RECOMENDARIA = ( # não mudar a ordem dos números
        (1, "Não recomendo"),
        (2, "Recomendo com ressalvas"),
        (3, "Recomendo fortemente"),
    )
    recomendaria = models.PositiveSmallIntegerField(choices=TIPO_RECOMENDARIA, null=True, blank=True,
                                                    help_text="O quanto você recomendaria fazermos um projeto de Casptone nos próximos semestres com a Empresa Parceira?")


    primeira_opcao = models.BooleanField("Primeira Opção", null=True, blank=True,
                                         help_text="Agora que você conhece mais da Empresa Parceira, essa seria uma das primeiras opções para você fazer estágio ou ser contratado de forma efetiva?")

    TIPO_PROPOSTA = ( # não mudar a ordem dos números
        (1, "Recebi convite e apliquei"),
        (2, "Não recebi convite, mas apliquei"),
        (3, "Recebi convite, mas não apliquei"),
        (4, "Não recebi, nem apliquei"),
        (5, "Não haviam vagas em aberto"),
    )
    proposta = models.PositiveSmallIntegerField(choices=TIPO_PROPOSTA, null=True, blank=True,
                                                    help_text="Tendo ou não buscado alguma proposta da Empresa Parceira para estágio ou contrato de trabalho.")


    TIPO_TRABALHANDO = ( # não mudar a ordem dos números
        (1, "Empresa do Projeto do PFE"),
        (2, "Outra"),
        (3, "Ainda não"),
        (4, "Prefiro não responder"),
    )
    trabalhando = models.PositiveSmallIntegerField(choices=TIPO_TRABALHANDO, null=True, blank=True,
                                                    help_text="Você já está trabalhando (ou em vias de trabalhar) em alguma empresa?")

    outros = models.TextField(max_length=1000, null=True, blank=True,
                              help_text="Feedback Outros")

    def __str__(self):
        return str(self.momento) + " - " + str(self.estudante) + " : " + str(self.projeto)



class Conexao(models.Model):
    """Controla como um usuário se conecta a um projeto."""

    parceiro = models.ForeignKey("users.Parceiro", null=True,
                                 on_delete=models.SET_NULL,
                                 help_text="parceiro que se conecta ao projeto")

    projeto = models.ForeignKey(Projeto, null=True, on_delete=models.CASCADE,
                                help_text="projeto que possui vínculo da conexão")
    
    observacao = models.TextField(max_length=256, null=True, blank=True,
                                  help_text="qualquer observação relevante")

    papel = {
       "gestor_responsavel": {"nome": "Gestor Responsável", "nome_en": "Responsible Manager", "sigla": "GR", "cor": "#2563EB"},
       "mentor_tecnico": {"nome": "Mentoria Técnica", "nome_en": "Technical Mentoring", "sigla": "MT", "cor": "#16A34A"},
       "recursos_humanos" : {"nome": "Área Administrativa", "nome_en": "Administrative Area", "sigla": "AA", "cor": "#D97706"},
       "colaboracao" : {"nome": "Colaboração Externa", "nome_en": "External Collaboration", "sigla": "CE", "cor": "#7C3AED"},
    }

    gestor_responsavel = models.BooleanField(papel["gestor_responsavel"]["nome"], default=False)
    mentor_tecnico = models.BooleanField(papel["mentor_tecnico"]["nome"], default=False)
    recursos_humanos = models.BooleanField(papel["recursos_humanos"]["nome"], default=False)
    colaboracao = models.BooleanField(papel["colaboracao"]["nome"], default=False)

    def get_papeis(self):
        texto = []
        for field in Conexao.papel:
            if getattr(self, field):
                texto += [Conexao.papel[field]]
        return texto
    
    def get_projeto(self):
        """Retorna o projeto da conexão."""
        return self.projeto
    
    def __str__(self):
        texto = ""
        if self.parceiro:
            texto += self.parceiro.user.get_full_name()
        texto += " >>> "
        if self.projeto and self.projeto.organizacao:
            texto += self.projeto.organizacao.sigla+" - "+self.projeto.get_titulo()+\
                " ("+str(self.projeto.ano)+"."+str(self.projeto.semestre)+")"
        return texto

    class Meta:
        verbose_name = "Conexão"
        verbose_name_plural = "Conexões"
        constraints = [
            models.UniqueConstraint(
                fields=["parceiro", "projeto"],
                name="unique_conexao_parceiro_projeto",
            )
        ]


class Coorientador(models.Model):
    """Controla lista de coorientadores por projeto."""

    usuario = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="coorientador de um projeto")
    
    projeto = models.ForeignKey(Projeto, null=True, blank=True, on_delete=models.CASCADE,
                                help_text="projeto que foi coorientado")
    
    observacao = models.TextField(max_length=256, null=True, blank=True,
                                  help_text="qualquer observação relevante")

    def __str__(self):
        mensagem = ""
        if self.usuario:
            mensagem += self.usuario.get_full_name()
        else:
            mensagem += "USUÁRIO NÃO DEFINIDO"
        mensagem += " >>> "
        if self.projeto:
            mensagem += self.projeto.get_titulo()+\
                " ("+str(self.projeto.ano)+"."+str(self.projeto.semestre)+")"
        else:
            mensagem += "PROJETO NÃO DEFINIDO"
        return mensagem

    class Meta:
        verbose_name = "Coorientador"
        verbose_name_plural = "Coorientadores"


class ObjetivosDeAprendizagem(models.Model):
    """Objetidos de Aprendizagem do curso."""

    sigla = models.CharField("sigla", max_length=3, null=True, blank=True,
                             help_text="Sigla do objetivo de aprendizagem")

    titulo = models.TextField("Título", max_length=128, null=True, blank=True,
                              help_text="Título do objetivo de aprendizagem")

    titulo_en = models.TextField("Título Inglês", max_length=128, null=True, blank=True,
                                 help_text="Título do objetivo de aprendizagem em inglês")

    objetivo = models.TextField(max_length=256, null=True, blank=True,
                                help_text="Descrição do objetivo de aprendizagem")

    objetivo_en = models.TextField(max_length=256, null=True, blank=True,
                                   help_text="Descrição do objetivo de aprendizagem")

    rubrica = models.TextField(max_length=64000, null=True, blank=True,
                                help_text="Rubrica de avaliação do objetivo de aprendizagem")
    


    # Rubricas de Grupo Intermediárias e Finais
    rubrica_intermediaria_I = models.TextField(max_length=1024, null=True, blank=True,
                                               help_text="Rubrica intermediária do conceito I")
    rubrica_final_I = models.TextField(max_length=1024, null=True, blank=True,
                                       help_text="Rubrica final do conceito I")
    rubrica_intermediaria_D = models.TextField(max_length=1024, null=True, blank=True,
                                               help_text="Rubrica intermediária do conceito D")
    rubrica_final_D = models.TextField(max_length=1024, null=True, blank=True,
                                       help_text="Rubrica final do conceito D")
    rubrica_intermediaria_C = models.TextField(max_length=1024, null=True, blank=True,
                                               help_text="Rubrica intermediária do conceito C")
    rubrica_final_C = models.TextField(max_length=1024, null=True, blank=True,
                                       help_text="Rubrica final do conceito C")
    rubrica_intermediaria_B = models.TextField(max_length=1024, null=True, blank=True,
                                               help_text="Rubrica intermediária do conceito B")
    rubrica_final_B = models.TextField(max_length=1024, null=True, blank=True,
                                       help_text="Rubrica final do conceito B")
    rubrica_intermediaria_A = models.TextField(max_length=1024, null=True, blank=True,
                                               help_text="Rubrica intermediária do conceito A")
    rubrica_final_A = models.TextField(max_length=1024, null=True, blank=True,
                                       help_text="Rubrica final do conceito A")



    # Rubricas de Individuais Intermediárias e Finais
    rubrica_intermediaria_individual_I = models.TextField(max_length=1024, null=True, blank=True,
                                                         help_text="Rubrica intermediária do conceito I")
    rubrica_final_individual_I = models.TextField(max_length=1024, null=True, blank=True,
                                                 help_text="Rubrica final do conceito I")
    rubrica_intermediaria_individual_D = models.TextField(max_length=1024, null=True, blank=True,
                                                         help_text="Rubrica intermediária do conceito D")
    rubrica_final_individual_D = models.TextField(max_length=1024, null=True, blank=True,
                                                 help_text="Rubrica final do conceito D")
    rubrica_intermediaria_individual_C = models.TextField(max_length=1024, null=True, blank=True,
                                                         help_text="Rubrica intermediária do conceito C")
    rubrica_final_individual_C = models.TextField(max_length=1024, null=True, blank=True,
                                                 help_text="Rubrica final do conceito C")
    rubrica_intermediaria_individual_B = models.TextField(max_length=1024, null=True, blank=True,
                                                         help_text="Rubrica intermediária do conceito B")
    rubrica_final_individual_B = models.TextField(max_length=1024, null=True, blank=True,
                                                 help_text="Rubrica final do conceito B")
    rubrica_intermediaria_individual_A = models.TextField(max_length=1024, null=True, blank=True,
                                                         help_text="Rubrica intermediária do conceito A")
    rubrica_final_individual_A = models.TextField(max_length=1024, null=True, blank=True,
                                                 help_text="Rubrica final do conceito A")



    # Rubricas de Grupo Intermediárias e Finais em Inglês
    rubrica_intermediaria_I_en = models.TextField(max_length=1024, null=True, blank=True,
                                               help_text="Rubrica intermediária do conceito I")
    rubrica_final_I_en = models.TextField(max_length=1024, null=True, blank=True,
                                       help_text="Rubrica final do conceito I")
    rubrica_intermediaria_D_en = models.TextField(max_length=1024, null=True, blank=True,
                                               help_text="Rubrica intermediária do conceito D")
    rubrica_final_D_en = models.TextField(max_length=1024, null=True, blank=True,
                                       help_text="Rubrica final do conceito D")
    rubrica_intermediaria_C_en = models.TextField(max_length=1024, null=True, blank=True,
                                               help_text="Rubrica intermediária do conceito C")
    rubrica_final_C_en = models.TextField(max_length=1024, null=True, blank=True,
                                       help_text="Rubrica final do conceito C")
    rubrica_intermediaria_B_en = models.TextField(max_length=1024, null=True, blank=True,
                                               help_text="Rubrica intermediária do conceito B")
    rubrica_final_B_en = models.TextField(max_length=1024, null=True, blank=True,
                                       help_text="Rubrica final do conceito B")
    rubrica_intermediaria_A_en = models.TextField(max_length=1024, null=True, blank=True,
                                               help_text="Rubrica intermediária do conceito A")
    rubrica_final_A_en = models.TextField(max_length=1024, null=True, blank=True,
                                       help_text="Rubrica final do conceito A")



    # Rubricas de Individuais Intermediárias e Finais em Inglês
    rubrica_intermediaria_individual_I_en = models.TextField(max_length=1024, null=True, blank=True,
                                                         help_text="Rubrica intermediária do conceito I")
    rubrica_final_individual_I_en = models.TextField(max_length=1024, null=True, blank=True,
                                                 help_text="Rubrica final do conceito I")
    rubrica_intermediaria_individual_D_en = models.TextField(max_length=1024, null=True, blank=True,
                                                         help_text="Rubrica intermediária do conceito D")
    rubrica_final_individual_D_en = models.TextField(max_length=1024, null=True, blank=True,
                                                 help_text="Rubrica final do conceito D")
    rubrica_intermediaria_individual_C_en = models.TextField(max_length=1024, null=True, blank=True,
                                                         help_text="Rubrica intermediária do conceito C")
    rubrica_final_individual_C_en = models.TextField(max_length=1024, null=True, blank=True,
                                                 help_text="Rubrica final do conceito C")
    rubrica_intermediaria_individual_B_en = models.TextField(max_length=1024, null=True, blank=True,
                                                         help_text="Rubrica intermediária do conceito B")
    rubrica_final_individual_B_en = models.TextField(max_length=1024, null=True, blank=True,
                                                 help_text="Rubrica final do conceito B")
    rubrica_intermediaria_individual_A_en = models.TextField(max_length=1024, null=True, blank=True,
                                                         help_text="Rubrica intermediária do conceito A")
    rubrica_final_individual_A_en = models.TextField(max_length=1024, null=True, blank=True,
                                                 help_text="Rubrica final do conceito A")
    #### ˆˆˆˆˆˆˆˆˆˆ #####
    
    
    data_inicial = models.DateField("Data Inicial", null=True, blank=True,
                                    help_text="Data Inicial de Uso")

    data_final = models.DateField("Data Final", null=True, blank=True,
                                  help_text="Data Final de Uso")

    ordem = models.PositiveSmallIntegerField(help_text="ordem para aparecer nas listas")



    ## ISSO ABAIXO PRECISA SER REMOVIDO MAS AINDA ESTÁ EM USO
    avaliacao_aluno = models.BooleanField("Avaliação do Aluno", default=False,
                                          help_text="Avaliação do Aluno (AA)")

    avaliacao_banca = models.BooleanField("Avaliação da Banca", default=False,
                                          help_text="Avaliação da Banca (AB)")

    avaliacao_grupo = models.BooleanField("Avaliação do Grupo", default=False,
                                          help_text="Avaliação do Grupo (AG)")

    avaliacao_falconi = models.BooleanField("Avaliação Falconi", default=False,
                                            help_text="Avaliação Falconi (AF)")
    #### ˆˆˆˆˆˆˆˆˆˆˆˆˆˆˆˆˆ^####


    def __str__(self):
        data_inicial = str(self.data_inicial) if self.data_inicial else ""
        data_final = str(self.data_final) if self.data_final else "hoje"
        return f"{self.titulo}  [ {data_inicial} -> {data_final} ]"

    def get_rubrica(self):
        return json.loads(self.rubrica)

    class Meta:
        verbose_name = "ObjetivosDeAprendizagem"
        verbose_name_plural = "ObjetivosDeAprendizagem"
        ordering = ["ordem", "data_inicial"]


class Avaliacao2(models.Model):
    """Avaliações realizadas durante o projeto."""

    # DEFINE O TIPO DE AVALIAÇÃO
    exame = models.ForeignKey("academica.Exame", null=True, on_delete=models.SET_NULL,
                                 help_text="Tipo de avaliação")

    momento = models.DateTimeField(default=datetime.datetime.now, blank=True,
                                   help_text="Data e hora da avaliação") # hora ordena para dia

    peso = models.FloatField("Peso", validators=[MinValueValidator(0), MaxValueValidator(100)], null=True, blank=True,
                             help_text="Peso da avaliação na média em % (varia de 0 a 100)")

    # A nota será convertida para rubricas se necessário
    nota = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)

    # Somente útil para Bancas
    avaliador = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name="avaliador",
                                  help_text="avaliador do projeto")

    # Para Bancas e Entregas em Grupo (quando avaliando o grupo inteiro)
    projeto = models.ForeignKey(Projeto, null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="projeto que foi avaliado")

    # Para Alocações dos estudantes (caso um aluno reprove ele teria duas alocações)
    alocacao = models.ForeignKey("users.Alocacao", null=True, blank=True,
                                 on_delete=models.SET_NULL,
                                 related_name="projeto_alocado_avaliacao",
                                 help_text="relacao de alocação entre projeto e estudante")

    objetivo = models.ForeignKey(ObjetivosDeAprendizagem, related_name="objetivo_avaliacao",
                                 on_delete=models.SET_NULL, null=True, blank=True,
                                 help_text="Objetivo de Aprendizagem")

    na = models.BooleanField("Não Avaliado", default=False,
                             help_text="Caso o avaliador não tenha avaliado esse quesito")
    
    primeiro_momento = models.DateTimeField(default=datetime.datetime.now, blank=True,
                                            help_text="Data e hora da primeira ver que a avaliação foi feita (para controle de professores)")

    def __str__(self):
        exame_titulo = str(self.exame.titulo)[:8] if self.exame and self.exame.titulo else "SEM_EXAME"
        projeto_str = str(self.projeto.get_titulo_org())[:12] if self.projeto else "SEM_PROJETO"
        avaliador_str = str(self.avaliador) if self.avaliador else "SEM_AVALIADOR"
        return f"{exame_titulo} > {projeto_str} > {avaliador_str}"

    class Meta:
        verbose_name = "Avaliação2"
        verbose_name_plural = "Avaliações2"
        ordering = ["projeto__ano", "projeto__semestre", "momento"]  # Projeto ordena por ano e semestre e precisa para o get_editions

    def get_conceito(self):
        return converte_letra(self.nota)

    def get_conceitoX(self):
        return converte_letra(self.nota, mais="X")



class Avaliacao_Velha(models.Model):
    """Quando avaliações de banca são refeitas, as antigas vem para essa base de dados."""

    # DEFINE O TIPO DE AVALIAÇÃO
    exame = models.ForeignKey("academica.Exame", null=True, blank=True, on_delete=models.SET_NULL,
                                 help_text="Tipo de avaliação")

    momento = models.DateTimeField(default=datetime.datetime.now, blank=True,
                                   help_text="Data e hora da comunicação") # hora ordena para dia

    peso = models.FloatField("Peso", validators=[MinValueValidator(0), MaxValueValidator(100)],
                             null=True, blank=True,
                             help_text="Pesa da avaliação na média (bancas compartilham peso)",
                             default=10) # 10% para as bancas

    # A nota será convertida para rubricas se necessário
    nota = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)

    # Somente útil para Bancas
    avaliador = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                                  help_text="avaliador do projeto")

    # Para Bancas e Entregas em Grupo (quando avaliando o grupo inteiro)
    projeto = models.ForeignKey(Projeto, null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="projeto que foi avaliado")

    # Para Alocações dos estudantes (caso um aluno reprove ele teria duas alocações)
    alocacao = models.ForeignKey("users.Alocacao", null=True, blank=True,
                                 on_delete=models.SET_NULL,
                                 related_name="projeto_alocado_avaliacao_velha",
                                 help_text="relacao de alocação entre projeto e estudante")

    objetivo = models.ForeignKey(ObjetivosDeAprendizagem, related_name="objetivo_avaliacao_velha",
                                 on_delete=models.SET_NULL, null=True, blank=True,
                                 help_text="Objetivo de Aprendizagem")

    na = models.BooleanField("Não Avaliado", default=False,
                             help_text="Caso o avaliador não tenha avaliado esse quesito")

    def __str__(self):
        return f"{str(self.exame.titulo)[:8]} > {str(self.projeto)[:12]} > {str(self.avaliador)}"

    class Meta:
        verbose_name = "Avaliação Velha"
        verbose_name_plural = "Avaliações Velhas"
        ordering = ["momento",]


class Reprovacao(models.Model):
    """Reprovações controladas por falha em Objetivos de Aprendizagem."""

    # Para Alocações dos estudantes (caso um aluno reprove ele teria duas alocações)
    alocacao = models.ForeignKey("users.Alocacao", null=True, on_delete=models.SET_NULL,
                                 related_name="projeto_alocado_reprovacao",
                                 help_text="alocação que sofreu reprovação")

    # A nota será convertida para rubricas se necessário
    nota = models.DecimalField(max_digits=4, decimal_places=2)

    def __str__(self):
        return str(self.alocacao) + "Nota: " + str(self.nota)

    class Meta:
        verbose_name = "Reprovação"
        verbose_name_plural = "Reprovações"


class Observacao(models.Model):
    """Observações realizadas durante avaliações."""

    # DEFINE O TIPO DE AVALIAÇÃO
    exame = models.ForeignKey("academica.Exame", null=True, blank=True, on_delete=models.SET_NULL,
                                 help_text="Tipo de avaliação")
    
    momento = models.DateTimeField(default=datetime.datetime.now, blank=True,
                                   help_text="Data e hora da comunicação") # hora ordena para dia

    # Somente útil para Bancas
    avaliador = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                                  help_text="avaliador do projeto")

    # Para Bancas e Entregas em Grupo
    projeto = models.ForeignKey(Projeto, null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="projeto que foi avaliado")

    # Para Alocações dos estudantes (caso um aluno reprove ele teria duas alocações)
    alocacao = models.ForeignKey("users.Alocacao", null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name="observacao_alocado",
                                 help_text="relacao de alocação entre projeto e estudante")

    # Se houver, usando pois no Blackboard alguns estão dessa forma
    objetivo = models.ForeignKey(ObjetivosDeAprendizagem, related_name="objetivo_observacao",
                                 on_delete=models.SET_NULL, null=True, blank=True,
                                 help_text="Objetivo de Aprendizagem")

    observacoes_orientador = models.TextField(max_length=5000, null=True, blank=True,
                                   help_text="Observações a serem compartilhadas somente com o orientador do projeto")

    observacoes_estudantes = models.TextField(max_length=5000, null=True, blank=True,
                                   help_text="Observações a serem compartilhadas com os estudantes do projeto")
    
    destaque = models.BooleanField("Destaque", default=False,
                                   help_text="Caso o resultado da avaliação demonstre destaque")

    # Design Signature

    entender = models.PositiveSmallIntegerField("entender", default=0)
    idear = models.PositiveSmallIntegerField("idear", default=0)
    prototipar = models.PositiveSmallIntegerField("prototipar", default=0)
    testar = models.PositiveSmallIntegerField("testar", default=0)
    implementar = models.PositiveSmallIntegerField("implementar", default=0)

    def __str__(self):
        return "Obs. tipo: " + str(self.exame) + " = " + str(self.observacoes_orientador)[:6] + "..."

    class Meta:
        verbose_name = "Observação"
        verbose_name_plural = "Observações"


class RubricaEvidenciaAvaliacao(models.Model):
    """Rascunho e auditoria de avaliação assistida por evidências."""

    STATUS_CHOICES = (
        ("draft", "Rascunho"),
        ("confirmed", "Confirmada"),
    )

    banca = models.ForeignKey(Banca, null=True, blank=True, on_delete=models.SET_NULL,
                              help_text="Banca avaliada pelo fluxo assistido")
    exame = models.ForeignKey("academica.Exame", null=True, blank=True, on_delete=models.SET_NULL,
                              help_text="Exame associado à avaliação")
    projeto = models.ForeignKey(Projeto, null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="Projeto avaliado")
    alocacao = models.ForeignKey("users.Alocacao", null=True, blank=True, on_delete=models.SET_NULL,
                                 help_text="Alocação avaliada, quando aplicável")
    objetivo = models.ForeignKey(ObjetivosDeAprendizagem, null=True, blank=True, on_delete=models.SET_NULL,
                                 help_text="Objetivo de aprendizagem associado à rubrica")
    avaliador = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                                  help_text="Professor avaliador")

    rubric_id = models.CharField(max_length=80, help_text="ID da rubrica configurada")
    schema_version = models.CharField(max_length=32, help_text="Versão do schema da rubrica")
    config_hash = models.CharField(max_length=64, blank=True, help_text="Hash do arquivo de configuração usado")

    answers_json = models.TextField(default="{}", blank=True, help_text="Respostas selecionadas por nó")
    path_json = models.TextField(default="[]", blank=True, help_text="Caminho percorrido no fluxo")
    evidence_json = models.TextField(default="[]", blank=True, help_text="Evidências registradas")
    dimension_results_json = models.TextField(default="[]", blank=True, help_text="Resultados por dimensão")
    applied_caps_json = models.TextField(default="[]", blank=True, help_text="Limites aplicados")
    warnings_json = models.TextField(default="[]", blank=True, help_text="Alertas gerados")
    rationale_json = models.TextField(default="[]", blank=True, help_text="Racional determinístico da recomendação")

    recommended_grade = models.CharField(max_length=16, blank=True, help_text="Menção recomendada originalmente")
    final_grade = models.CharField(max_length=16, blank=True, help_text="Menção final escolhida pelo professor")
    override_reason = models.TextField(blank=True, help_text="Justificativa quando a menção final difere da recomendação")
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default="draft")
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Rubrica por Evidências"
        verbose_name_plural = "Rubricas por Evidências"
        ordering = ["-updated_at"]

    def __str__(self):
        return "{0} > {1} > {2}".format(self.rubric_id, self.projeto, self.avaliador)


class Observacao_Velha(models.Model):
    """Quando Observações de banca são refeitas, as antigas vem para essa base de dados."""

    # DEFINE O TIPO DE AVALIAÇÃO
    exame = models.ForeignKey("academica.Exame", null=True, blank=True, on_delete=models.SET_NULL,
                                 help_text="Tipo de avaliação")
    
    momento = models.DateTimeField(default=datetime.datetime.now, blank=True,
                                   help_text="Data e hora da comunicação") # hora ordena para dia

    # Somente útil para Bancas
    avaliador = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                                  help_text="avaliador do projeto")

    # Para Bancas e Entregas em Grupo
    projeto = models.ForeignKey(Projeto, null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="projeto que foi avaliado")

    # Para Alocações dos estudantes (caso um aluno reprove ele teria duas alocações)
    alocacao = models.ForeignKey("users.Alocacao", null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name="observacao_velha_alocado",
                                 help_text="relacao de alocação entre projeto e estudante")

    # Se houver, usando pois no Blackboard alguns estão dessa forma
    objetivo = models.ForeignKey(ObjetivosDeAprendizagem, related_name="objetivo_observacao_velha",
                                 on_delete=models.SET_NULL, null=True, blank=True,
                                 help_text="Objetivo de Aprendizagem")

    observacoes_orientador = models.TextField(max_length=5000, null=True, blank=True,
                                   help_text="Observações a serem compartilhadas somente com o orientador do projeto")

    observacoes_estudantes = models.TextField(max_length=5000, null=True, blank=True,
                                   help_text="Observações a serem compartilhadas com os estudantes do projeto")

    def __str__(self):
        return "Observação velha tipo : " + str(self.exame)

    class Meta:
        verbose_name = "Observação Velha"
        verbose_name_plural = "Observações Velhas"
        

class Certificado(models.Model):
    """Certificados."""

    usuario = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="pessoa que recebeu o certificado")
    
    projeto = models.ForeignKey(Projeto, null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="projeto relacionado ao certificado")
    
    alocacao = models.ForeignKey("users.Alocacao", null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="alocação relacionada ao certificado")
    
    data = models.DateField(default=datetime.date.today, blank=True,
                            help_text="data do certificado")

    tipo_certificado = models.ForeignKey("administracao.TipoCertificado", null=True, blank=True, on_delete=models.SET_NULL,
                                         help_text="Tipo de certificado")

    observacao = models.TextField(max_length=256, null=True, blank=True,
                                  help_text="qualquer observação relevante")

    documento = models.FileField("Documento", upload_to=get_upload_path, null=True, blank=True,
                                 help_text="Documento Digital")

    def __str__(self):
        texto = self.usuario.get_full_name() + " >>> "
        if self.projeto:
            texto += self.projeto.get_titulo()
            texto += " (" + str(self.projeto.ano) + "." + str(self.projeto.semestre) + ")"
        return texto

    def file_name(self):
        return self.documento.name.split('/')[-1]

    # Usado para envio de email dos certificados
    def get_banca(self):
        """Retorna banca relacionada ao certificado."""
        if self.projeto:
            if self.tipo_certificado.titulo == "Membro de Banca Intermediária": 
                return Banca.objects.filter(projeto=self.projeto, tipo_evento__sigla="BI").last()  # (1, "Intermediária"),
            if self.tipo_certificado.titulo == "Membro de Banca Final":
                return Banca.objects.filter(projeto=self.projeto, tipo_evento__sigla="BF").last()  # (0, "Final"),
            if self.tipo_certificado.titulo == "Membro da Banca Falconi":
                return Banca.objects.filter(projeto=self.projeto, tipo_evento__sigla="F").last()  # (2, "Certificação Falconi"),
            if self.tipo_certificado.titulo == "Membro de Banca de Probation":
                return Banca.objects.filter(projeto=self.projeto, tipo_evento__sigla="P").last()  # (3, "Probation"),
        return None
    
    def get_projeto(self):
        """Retorna o projeto do certificado."""
        if self.alocacao:
            return self.alocacao.projeto
        if self.projeto:
            return self.projeto
        return None

    class Meta:
        verbose_name = "Certificado"
        verbose_name_plural = "Certificados"


class Area(models.Model):
    """Areas de interesse para projetos e pessoas."""

    titulo = models.CharField("Título", max_length=48, null=True, blank=True,
                              help_text="Titulo da área de interesse")
    
    titulo_en = models.CharField("Título Inglês", max_length=48, null=True, blank=True,
                                 help_text="Titulo da área de interesse em inglês")

    descricao = models.CharField("Descrição", max_length=512, null=True, blank=True,
                                 help_text="Descrição da área de interesse")
    
    descricao_en = models.CharField("Descrição Inglês", max_length=512, null=True, blank=True,
                                    help_text="Descrição da área de interesse em inglês")

    ativa = models.BooleanField("Ativa", default=True,
                                 help_text="Se a área de interesse está ativa")
    ativa_de = models.DateField("Ativa Desde", null=True, blank=True, default=datetime.date.today,
                                help_text="Desde quando a área de interesse está ativa")
    ativa_ate = models.DateField("Ativa Até", null=True, blank=True,
                                help_text="Até quando a área de interesse está ativa ")

    def __str__(self):
        return self.titulo

    class Meta:
        verbose_name = "Área"
        verbose_name_plural = "Áreas"
        ordering = ["titulo"]

class AreaDeInteresse(models.Model):
    """Usado para fazer o mapeando da proposta ou da pessoa para área de interesse."""

    # As áreas são de interesse ou do usuário ou da proposta (que passa para o projeto)
    usuario = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="área de interessada da pessoa")
    
    proposta = models.ForeignKey(Proposta, null=True, blank=True, on_delete=models.SET_NULL,
                                 help_text="área de interesse da proposta")

    # Campo para especificar uma outra área que não a da lista de áreas controladas
    outras = models.CharField("Outras", max_length=256, null=True, blank=True,
                              help_text="Outras áreas de interesse")

    area = models.ForeignKey(Area, null=True, blank=True, on_delete=models.SET_NULL,
                             help_text="área de interesse")

    TIPO_INTERESSE = ( # não mudar a ordem dos números
        (1, "Muito Interesse"),
        (2, "Interesse Médio"),
        (3, "Interesse Complementar"),
    )
    nivel_interesse = models.PositiveSmallIntegerField("Nível de Interesse", null=True, blank=True, choices=TIPO_INTERESSE,
                                                       help_text="Nível de interesse da área (1-3) sendo 1 o mais interesse e 3 o menos interesse")

    class Meta:
        verbose_name = "Área de Interesse"
        verbose_name_plural = "Áreas de Interesse"

    def __str__(self):
        if self.usuario:
            if self.outras:
                return self.usuario.get_full_name()+" >>> "+self.outras
            return self.usuario.get_full_name()+" >>> "+str(self.area)
        if self.proposta:
            if self.outras:
                return self.proposta.titulo+" >>> "+self.outras
            return self.proposta.titulo+" >>> "+str(self.area)
        if self.outras:
            return self.outras
        return str(self.area)


class Reuniao(models.Model):
    """Modelo para representar uma reunião."""

    titulo = models.CharField("Título", max_length=256, null=True, blank=True,
                               help_text="Título da reunião")
    anotacoes = models.TextField("Descrição", max_length=9000, null=True, blank=True,
                                 help_text="Anotações coletadas durante a reunião")
    explicacoes = models.TextField("Explicações", max_length=9000, null=True, blank=True,
                                   help_text="Explicações para os participantes da futura reunião")
    criacao = models.DateTimeField("Data de Criação", default=datetime.datetime.now,
                                   help_text="Data e hora de quando a reunião foi criada")
    usuario = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="Usuário que criou a reunião", related_name="reuniao_usuario")
    atualizado_por = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="Usuário que atualizou a reunião", related_name="reuniao_atualizado_por")
    data_hora = models.DateTimeField("Data e Hora", null=True, blank=True)
    local = models.CharField("Local", max_length=128, blank=True)
    participantes = models.ManyToManyField("users.PFEUser", verbose_name="Participantes", blank=True, help_text="Participantes da reunião", through="ReuniaoParticipante")

    projeto = models.ForeignKey(Projeto, null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="Projeto relacionado à reunião")
    travado = models.BooleanField("Travado", default=False,
                                  help_text="Se a reunião está travada")

    visita_externa = models.BooleanField("Visita Externa", default=False,
                                         help_text="Se a reunião é uma visita externa")

    anexo = models.ForeignKey("projetos.Documento", null=True, blank=True, on_delete=models.SET_NULL,
                               help_text="Documento anexado a reunião")

    TIPO_REUNIAO = (
        (0, "Genérica", "Generic"),
        (1, "Orientador", "Advisor"),
        (2, "Organização Parceira", "Partner Organization"),
        (3, "Executiva Intermediária", "Executive Intermediate"),
        (4, "Executiva Final", "Executive Final"),
    )
    tipo_reuniao = models.IntegerField(choices=[subl[:2] for subl in TIPO_REUNIAO],
                                       null=True, blank=True, default=0)

    ### Dados para integração com calendário (iCal, Google Calendar, etc.) ###
    calendar_uid = models.CharField(max_length=255, null=True, blank=True, help_text="UID persistente para convites de calendário")
    calendar_sequence = models.PositiveIntegerField(default=0, help_text="Sequência de atualização do convite de calendário")
    calendar_last_sent_at = models.DateTimeField(null=True, blank=True, help_text="Data e hora do último envio de convite")
    calendar_last_method = models.CharField(max_length=10, null=True, blank=True, help_text="Último método do convite enviado (REQUEST/CANCEL)")
    ### ------------------------------------------------------------------ ###

    def __str__(self):
        return f"{self.titulo}: {self.data_hora.strftime('%d/%m/%Y %H:%M')}"

    def get_title(self):
        return f"Reunião: {self.titulo}"

    def get_data(self):
        return self.data_hora

    def get_projeto(self):
        return self.projeto

    class Meta:
        verbose_name = "Reunião"
        verbose_name_plural = "Reuniões"



class Desconto(models.Model):
    """Descontos em notas devido a atrasos de entregas em um projeto."""

    # Valor numérico do desconto
    nota = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)

    evento = models.ForeignKey(Evento, null=True, blank=True, on_delete=models.SET_NULL,
                               help_text="Evento que gerou o desconto")

    reuniao = models.ForeignKey(Reuniao, null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="Reunião que gerou o desconto")

    encontro = models.ForeignKey(Encontro, null=True, blank=True, on_delete=models.SET_NULL,
                                  help_text="Encontro que gerou o desconto")

    abonado = models.ForeignKey("users.PFEUser", on_delete=models.SET_NULL, null=True, blank=True,
                                help_text="Se o desconto foi abonado (não aplicado) por quem")

    # Para Entregas em Grupo (Relatório Preliminar)
    projeto = models.ForeignKey(Projeto, null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="projeto em questão")
    
    # Alocação na qual o desconto deve ser aplicado
    alocacao = models.ForeignKey("users.Alocacao", null=True, blank=True,
                                 on_delete=models.SET_NULL,
                                 related_name="projeto_alocado_desconto",
                                 help_text="relacao de alocação entre projeto e estudante")

    def get_referencia(self):
        if self.evento:
            return self.evento.get_title()
        elif self.reuniao:
            return self.reuniao.get_title()
        elif self.encontro:
            return self.encontro.get_title()
        return "Sem Referência"

    def get_data(self):
        if self.evento:
            return self.evento.get_data()
        elif self.reuniao:
            return self.reuniao.get_data()
        elif self.encontro:
            return self.encontro.get_data()
        return None
    
    def get_mensagem(self):
        data = self.get_data()
        if data:
            if isinstance(data, datetime.datetime):
                horario = data.strftime("%d/%m/%Y %H:%M")
            else:  # isinstance(data, datetime.date)
                horario = data.strftime("%d/%m/%Y")
        else:
            horario = "Data Não Definida"
        return f"[{self.nota}] " + self.get_referencia() + f" - {horario}"

    def get_afetado(self):
        if self.projeto:
            return self.projeto.get_titulo_org()
        elif self.alocacao:
            return self.alocacao.__str__()
        return "NÃO DEFINIDO"

    def __str__(self):    
        return f"{str(self.get_afetado())[:36]} [{self.get_referencia()}] > {str(self.nota)}"
        
    class Meta:
        verbose_name = "Desconto"
        verbose_name_plural = "Descontos"


class Pedido(models.Model):
    """Pedidos de recursos para os projetos."""
    projeto = models.ForeignKey("projetos.Projeto", on_delete=models.SET_NULL, null=True, blank=True)
    solicitante = models.ForeignKey("users.PFEUser", on_delete=models.SET_NULL, null=True, blank=True)
    data_solicitacao = models.DateTimeField(default=datetime.datetime.now)
    
    TIPO_PEDIDO = (
        ("github", "GitHub"),
        ("nuvem", "Nuvem"),
        ("rede", "Rede"),
        ("llm", "Chave API LLM"),
        ("overleaf", "Overleaf"),
        ("equipamento", "Equipamento"),
        ("compra", "Compra"),
        ("reuniao", "Reunião"),
        ("norma", "Norma Técnica"),
    )

    TIPO_PEDIDO_ICONES = {
        "github": "🗂️",
        "nuvem": "☁️",
        "rede": "🌐",
        "llm": "🤖",
        "overleaf": "📝",
        "equipamento": "🧰",
        "compra": "🛒",
        "reuniao": "📅",
        "norma": "📋",
    }

    TIPO_PEDIDO_MENU = {
        "github": {"pt": "Repositório (GitHub)", "en": "Repository (GitHub)"},
        "nuvem": {"pt": "Nuvem (AWS)", "en": "Cloud (AWS)"},
        "rede": {"pt": "Rede", "en": "Network"},
        "llm": {"pt": "Chaves API (LLM)", "en": "API Keys (LLM)"},
        "overleaf": {"pt": "LaTeX (Overleaf)", "en": "LaTeX (Overleaf)"},
        "equipamento": {"pt": "Equipamentos", "en": "Equipment"},
        "compra": {"pt": "Compras", "en": "Purchases"},
        "reuniao": {"pt": "Reunião", "en": "Meeting"},
        "norma": {"pt": "Norma Técnica", "en": "Technical Standard"},
    }
    tipo = models.CharField(max_length=20, choices=TIPO_PEDIDO)
    
    # Armazena os detalhes específicos em JSON
    dados = models.TextField("Dados", default="{}", help_text="Detalhes do pedido em formato JSON")
    
    STATUS_PEDIDO = (
        ("pendente", {"pt": "Pendente", "en": "Pending"}),
        ("aprovado", {"pt": "Aprovado", "en": "Approved"}),
        ("reprovado", {"pt": "Reprovado", "en": "Rejected"}),
    )
    status = models.CharField(max_length=20, choices=STATUS_PEDIDO, default="pendente")
    
    observacoes = models.TextField("Observações", max_length=3000, null=True, blank=True)
    anotacoes_internas = models.TextField("Anotações Internas", max_length=5000, null=True, blank=True,
                                          help_text="Anotações internas para acompanhamento do pedido pela equipe responsável.")
    
    resposta = models.TextField("Resposta da Coordenação/Equipe", max_length=3000, null=True, blank=True)
    historico_respostas = models.TextField("Histórico de Respostas", max_length=5000, null=True, blank=True,
                                           help_text="Registro de todas as respostas e interações relacionadas a este pedido, incluindo datas e autores das respostas.")
    data_resposta = models.DateTimeField("Data da Resposta", null=True, blank=True)
    respondente = models.ForeignKey("users.PFEUser", null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="pedido_respondente",
                                    help_text="pessoa que respondeu o pedido")

    class Meta:
        verbose_name = "Pedido de Recurso"
        verbose_name_plural = "Pedidos de Recursos"
        ordering = ["-data_solicitacao"]

    def __str__(self):
        return f"{self.get_tipo_display()} - {self.projeto}"

    @property
    def is_pendente(self):
        return self.status == "pendente"

    def get_status(self):
        return dict(self.STATUS_PEDIDO).get(self.status, {}).get("pt", "Desconecido")

    def get_status_en(self):
        return dict(self.STATUS_PEDIDO).get(self.status, {}).get("en", "Unknown")

    @property
    def dados_dict(self):
        try:
            return json.loads(self.dados)
        except:
            return {}

    @classmethod
    def get_tipos_menu(cls):
        """Retorna tipos de pedido para montar o menu da tela de recursos."""
        menu = []
        labels = dict(cls.TIPO_PEDIDO)
        for codigo, nome in cls.TIPO_PEDIDO:
            menu_label = cls.TIPO_PEDIDO_MENU.get(codigo, {})
            menu.append({
                "codigo": codigo,
                "icone": cls.TIPO_PEDIDO_ICONES.get(codigo, "❓"),
                "nome_pt": menu_label.get("pt", nome),
                "nome_en": menu_label.get("en", labels.get(codigo, nome)),
            })
        return menu

    def get_icone(self):
        return self.TIPO_PEDIDO_ICONES.get(self.tipo, '❓')

    def get_detalhes_completos(self):

        d = self.dados_dict
        html = "<ul style='padding-left: 20px; margin: 0;'>"
        
        if self.tipo == "github":
            html += f"<li>Repositório: {d.get('repo_nome', '')}</li>"
            pub = d.get("repo_publico")
            if pub:
                html += f"<li><b>Público:</b> Sim (Justificativa: {d.get('repo_publico_justificativa', 'N/A')})</li>"
            github_users = d.get("github_users", {})
            if github_users:
                html += f"<li>Membros:<ul>"
                for k, v in github_users.items():
                    try:
                        nome = PFEUser.objects.get(id=int(k)).get_full_name()
                    except:
                        nome = k
                    html += f"<li style='margin-left: 20px;'>{nome} ({v})</li>"
                html += "</ul></li>"

        elif self.tipo == "nuvem":
            html += f"<li>Serviços: {d.get('nuvem_servicos', '')}</li>"
            html += f"<li>Finalidade: {d.get('nuvem_finalidade', '')}"
            html += f"<li>Justificativa: {d.get('nuvem_justificativa', '')}</li>"

        elif self.tipo == "rede":
            html += f"<li>Tipo de solicitação: {d.get('rede_tipo', '')}</li>"
            html += f"<li>Justificativa técnica: {d.get('rede_justificativa', '')}</li>"

        elif self.tipo == "llm":
            html += f"<li>Estimativa de consumo: {d.get('llm_estimativa', '')}</li>"
            html += f"<li>Justificativa técnica: {d.get('llm_justificativa', '')}</li>"
            
        elif self.tipo == "overleaf":
            html += f"<li>Nome: {d.get('overleaf_nome', '')}</li>"
            html += f"<li>Descrição: {d.get('overleaf_descricao', '')}</li>"
            
        elif self.tipo == "equipamento":
            html += f"<li>Tipo: {d.get('equip_tipo', '')}</li>"
            html += f"<li>Detalhes: {d.get('equip_detalhes', '')}</li>"
            html += f"<li>Finalidade: {d.get('equip_finalidade', '')}</li>"
            
        elif self.tipo == "compra":
            html += f"<li>Item: {d.get('compra_item', '')} (Qtd: {d.get('compra_quantidade', 1)})</li>"
            html += f"<li>Justificativa: {d.get('compra_justificativa', '')}</li>"
            cotacoes = d.get('cotacoes', [])
            if cotacoes:
                html += "<li>Cotações:<ul>"
                for cotacao in cotacoes:
                    html += f"<li>{cotacao.get('fornecedor', 'Fornecedor Desconecido')} - R$ {cotacao.get('preco', 'Preço Desconecido')} - <a href='{cotacao.get('link', '#')}' target='_blank'>{cotacao.get('link', '#')}</a></li>"
                html += "</ul></li>"
            
        elif self.tipo == "reuniao":
            html += f"<li>Motivo: {d.get('reuniao_motivo', '')}</li>"
            html += f"<li>Descrição: {d.get('reuniao_descricao', '')}</li>"
            html += f"<li>Horários: {d.get('reuniao_horarios', '')}</li>"

        elif self.tipo == "norma":
            html += f"<li>Norma: {d.get('norma_nome', '')}</li>"
            html += f"<li>Referência: {d.get('norma_referencia', '')}</li>"

        html += f"<li>Observações: {self.observacoes or 'Nenhuma'}</li>"            
        html += "</ul>"
        return html
