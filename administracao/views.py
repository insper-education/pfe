#!/usr/bin/env python
"""
Desenvolvido para o Projeto Final de Engenharia.

Autor: Luciano Pereira Soares <lpsoares@insper.edu.br>
Data: 17 de Dezembro de 2020
"""

import os
import json
import re
import tablib
import axes.utils
import datetime
import logging
import requests
import sys
import django
import celery
import pkg_resources
import chardet
import csv

from collections import Counter, defaultdict
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.admin.models import LogEntry
from django.contrib.contenttypes.models import ContentType
from django.contrib.sessions.models import Session
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.db import connection
from django.db.models import OuterRef, Prefetch, Q, Subquery, prefetch_related_objects
from django.db.models.functions import Lower
from django.http import HttpResponse, HttpResponseNotFound, HttpResponseNotAllowed, JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils.datastructures import MultiValueDictKeyError
from django.utils import timezone

from axes.models import AccessAttempt, AccessLog

from .alocacao_grupos import ErroOtimizacao, otimizar_grupos
from .support import registra_organizacao, registro_usuario
from .support import usuario_sem_acesso, envia_senha_mensagem
from .support import puxa_github, backup_github
from .support2 import get_resource, get_queryset
from .support_excel import export_relatorio_projetos_xlsx

from academica.models import CodigoConduta

from administracao.models import Estrutura

from documentos.support import render_to_pdf

from estudantes.models import Pares, FeedbackPares

from operacional.models import Curso

from organizacoes.models import Segmento

from propostas.support import ordena_propostas

from projetos.models import Configuracao, Organizacao, Proposta, Projeto, Pedido, Conexao
from projetos.models import Avaliacao2, Feedback, Disciplina, Area
from projetos.models import Recomendada
from projetos.support import simple_upload, get_upload_path
from projetos.support2 import get_pares_colegas
from projetos.tasks import mediabackup as mediabackup_task
from projetos.tasks import backup as backup_task

from users.models import PFEUser, Aluno, Professor, Parceiro, Administrador
from users.models import Opcao, Alocacao
from users.support import adianta_semestre, adianta_semestre_conf, get_edicoes

from projetos.models import ObjetivosDeAprendizagem, AreaDeInteresse
from estudantes.models import Relato


from pfe.celery import APP as celery_app

# Get an instance of a logger
logger = logging.getLogger("django")


@login_required
@permission_required("users.view_administrador", raise_exception=True)
def index_administracao(request):
    """Mostra página principal para administração do sistema."""
    context = {"titulo": {"pt": "Administração", "en": "Administration"},}
    if "/administracao/administracao" in request.path:
        return render(request, "administracao/administracao.html", context=context)
    else:
        return render(request, "administracao/index_admin.html", context=context)


@login_required
@permission_required("users.view_administrador", raise_exception=True)
def index_carregar(request):
    """Para carregar dados de arquivos para o servidor."""
    context = {"titulo": {"pt": "Carregar Dados", "en": "Load Data"},}
    return render(request, "administracao/carregar.html", context=context)


@login_required
@transaction.atomic
@permission_required("projetos.add_disciplina", raise_exception=True)
def cadastrar_disciplina(request, proposta_id=None):
    """Cadastra disciplina na base de dados."""
    cabecalhos = [{"pt": "Disciplinas Cadastradas", "en": "Registered Courses"},]
    context = {
        "titulo": {"pt": "Cadastro de Disciplina", "en": "Course Registration"},
        "disciplinas": Disciplina.objects.all().order_by("nome"),
        "Disciplina": Disciplina,
        "cabecalhos": cabecalhos,
    }
    if request.method == "POST":
        try:
            assert "nome" in request.POST
            disciplina, _created = Disciplina.objects.get_or_create(nome=request.POST["nome"])
            if not _created:
                context["mensagem_alerta_fade"] = {"pt": "Conflito: Disciplina já cadastrada", "en": "Conflict: Course already registered"}
            else:
                disciplina.save()
                context["mensagem_alerta_fade"] = {"pt": "Disciplina cadastrada na base de dados.", "en": "Course registered in the database."}

        except:
            return HttpResponse("<h3 style='color:red'>Falha na inserção na base da dados.<br>"+settings.CONTATO+"<h3>")

    return render(request, "administracao/cadastra_disciplina.html", context=context)


@login_required
@transaction.atomic
@permission_required("users.altera_professor", raise_exception=True)
def cadastrar_organizacao(request, proposta_id=None):
    """Cadastra Organização na base de dados."""
    if request.method == "POST":

        if "nome" in request.POST and "sigla" in request.POST:

            org_ja_existe = Organizacao.objects.filter(nome=request.POST["nome"]) | Organizacao.objects.filter(sigla=request.POST["sigla"])
            if org_ja_existe:
                context = {
                    "voltar": True,
                    "organizacao": org_ja_existe.last(),
                    "area_principal": True,
                    "mensagem_erro": {"pt": "Conflito: Organização já cadastrada!", "en": "Conflict: Organization already registered!"},
                }

            else:
                organizacao, mensagem, codigo = registra_organizacao(request)
                if codigo != 200:
                    return HttpResponse(mensagem, status=codigo)

                context = {
                    "voltar": True,
                    "organizacao": organizacao,
                    "organizacoes_lista": True,
                    "area_principal": True,
                    "mensagem": {"pt": "Organização inserida na base de dados.", "en": "Organization inserted in the database."},
                }

        else:

            context = {
                "voltar": True,
                "area_principal": True,
                "mensagem_erro": {"pt": "Falha na inserção na base da dados.", "en": "Failed to insert into the database."},
            }

        return render(request, "generic_ml.html", context=context)

    proposta = None
    if proposta_id:
        proposta = get_object_or_404(Proposta, id=proposta_id)

    context = {
        "titulo": {"pt": "Cadastro de Organização", "en": "Organization Registration"},
        "proposta": proposta,
        "organizacao": Organizacao,
        "segmentos": Segmento.objects.all(),
    }
    
    return render(request, "administracao/cadastra_organizacao.html", context=context)


@login_required
@transaction.atomic
@permission_required("users.altera_professor", raise_exception=True)
def edita_organizacao(request, primarykey):
    """Edita Organização na base de dados."""

    organizacao = get_object_or_404(Organizacao, id=primarykey)

    if request.method == "POST":

        if "nome" in request.POST and "sigla" in request.POST:

            _, mensagem, codigo = registra_organizacao(request, organizacao)
            if codigo != 200:
                return HttpResponse(mensagem, status=codigo)

            context = {
                "voltar": True,
                "organizacao": organizacao,
                "organizacoes_lista": True,
                "area_principal": True,
                "mensagem": {"pt": "Organização atualizada na base de dados.", "en": "Organization updated in the database."},
            }

        else:

            context = {
                "voltar": True,
                "area_principal": True,
                "mensagem_erro": {"pt": "Falha na inserção na base da dados.", "en": "Failed to insert into the database."},
            }

        return render(request, "generic_ml.html", context=context)

    context = {
        "titulo": {"pt": "Edição de Organização", "en": "Organization Edition"},
        "organizacao": organizacao,
        "segmentos": Segmento.objects.all(),
        "edicao": True,
    }

    return render(request, "administracao/cadastra_organizacao.html", context=context)


@login_required
@transaction.atomic
@permission_required("users.altera_professor", raise_exception=True)
def cadastrar_usuario(request):
    """Cadastra usuário na base de dados."""
    if request.method == "POST":

        if "email" in request.POST:

            usr_ja_existe = PFEUser.objects.filter(email=request.POST["email"])
            if usr_ja_existe:
                context = {
                    "voltar": True,
                    "usuario": usr_ja_existe.last(),
                    "area_principal": True,
                    "mensagem_erro": {"pt": "Conflito: Usuário já cadastrado!", "en": "Conflict: User already registered!"},
                }

            else:
                mensagem, codigo, user = registro_usuario(request)

                if user is not None and "envia" in request.POST:
                    mensagem_email, codigo_email = envia_senha_mensagem(user)
                    mensagem["pt"] += mensagem_email["pt"]
                    mensagem["en"] += mensagem_email["en"]
                    if codigo_email != 200:
                        return HttpResponse(mensagem, status=codigo_email)

                if codigo != 200:
                    return HttpResponse(mensagem, status=codigo)

                context = {
                    "voltar": True,
                    "usuario": user,
                    "area_principal": True,
                    "mensagem": mensagem,
                }
        else:
            context = {
                "voltar": True,
                "area_principal": True,
                "mensagem_erro": {"pt": "Falha na inserção na base da dados.", "en": "Failed to insert into the database."},
            }

        return render(request, "generic_ml.html", context=context)

    context = {
        "organizacoes": Organizacao.objects.all().order_by(Lower("nome")),
        "cursos": Curso.objects.all().order_by("id"),
        "PFEUser": PFEUser,
        "Professor": Professor,
        "Parceiro": Parceiro,
        "Estudante": Aluno,
        "titulo": {"pt": "Cadastro de Usuário", "en": "User Registration"},
    }

    # Passado o tipo e nome da organização do parceiro (se o caso) a ser cadastrado
    tipo = request.GET.get("tipo")
    if tipo == "parceiro":
        org_id = request.GET.get("organizacao")
        if org_id:
            try:
                context["organizacao_selecionada"] = Organizacao.objects.get(id=int(org_id))
            except (ValueError, Organizacao.DoesNotExist):
                return HttpResponseNotFound("<h1>Organização não encontrada!</h1>")
    elif tipo not in (None, "professor", "estudante"):
        return HttpResponseNotFound("<h1>Tipo não reconhecido!</h1>")
    if tipo:
        context["tipo"] = tipo
    
    proposta_id = request.GET.get("proposta", None)
    if proposta_id:
        proposta = get_object_or_404(Proposta, id=proposta_id)
        mensagem = ""
        if proposta.contatos_tecnicos and proposta.contatos_tecnicos.strip():
            mensagem += "<b>Contatos Técnicos apresentados na Propota: " + str(proposta.id) + "</b><br>"
            mensagem += proposta.contatos_tecnicos + "<br>"
        if proposta.contatos_administrativos and proposta.contatos_administrativos.strip():
            mensagem += "<b>Contatos Administrativos apresentados na Propota: " + str(proposta.id) + "</b><br>"
            mensagem += proposta.contatos_administrativos + "<br>"
        contatos = proposta.contatos.all()
        if contatos:
            mensagem += "<b>Contatos apresentados na Propota: " + str(proposta.id) + "</b><br>"
            mensagem += "<br>".join(str(contato) for contato in contatos) + "<br>"
        context["mensagem_aviso"] = {"pt": mensagem, "en": mensagem}

    for field in ["nome", "email", "telefone", "cargo"]:  # Outros campos que podem ser passados na URL
        val = request.GET.get(field)
        if val:
            context[field] = val

    base_url = reverse("cadastrar_usuario")
    endpoints = [
        {"path": f"{base_url}?tipo={{valor}}", "method": "GET", "description": "seleciona o tipo de usuário a ser cadastrado. Exemplo: tipo=professor ou tipo=estudante ou tipo=parceiro"},
        {"path": f"{base_url}?organizacao={{id}}", "method": "GET", "description": "seleciona a organização do parceiro a ser cadastrado. Exemplo: organizacao=3"},
        {"path": f"{base_url}?proposta={{id}}", "method": "GET", "description": "puxa os contatos da proposta para facilitar o cadastro. Exemplo: proposta=10"},
        {"path": f"{base_url}?nome={{valor}}", "method": "GET", "description": "preenche o campo nome no formulário. Exemplo: nome=Fulano da Silva"},
        {"path": f"{base_url}?email={{valor}}", "method": "GET", "description": "preenche o campo email no formulário. Exemplo: email=fulano@exemplo.com"},
        {"path": f"{base_url}?telefone={{valor}}", "method": "GET", "description": "preenche o campo telefone no formulário. Exemplo: telefone=11999999999"},
        {"path": f"{base_url}?cargo={{valor}}", "method": "GET", "description": "preenche o campo cargo no formulário. Exemplo: cargo=Gerente de TI"},
    ]
    context["endpoints"] = json.dumps(endpoints)

    return render(request, "administracao/cadastra_usuario.html", context)


@login_required
@transaction.atomic
@permission_required("users.altera_professor", raise_exception=True)
def edita_usuario(request, primarykey):
    """Edita cadastro de usuário na base de dados."""
    user = get_object_or_404(PFEUser, id=primarykey)

    if request.method == "POST":

        context = {
            "voltar": True,
            "cadastrar_usuario": True,
            "area_principal": True,
        }

        if "email" in request.POST:
            mensagem, codigo, _ = registro_usuario(request, user)
            
            if user is not None and "envia" in request.POST:
                    mensagem_email, codigo_email = envia_senha_mensagem(user)
                    mensagem["pt"] += mensagem_email["pt"]
                    mensagem["en"] += mensagem_email["en"]
                    if codigo_email != 200:
                        return HttpResponse(mensagem["pt"], status=codigo_email)

            if codigo != 200:
                return HttpResponse(mensagem, status=codigo)
            context["mensagem"] = mensagem

        else:
            context["mensagem_erro"] = {"pt": "Falha na inserção na base da dados.", "en": "Failed to insert into the database."}

        return render(request, "generic_ml.html", context=context)


    context = {
        "usuario": user,
        "organizacoes": Organizacao.objects.all().order_by(Lower("nome")),
        "cursos": Curso.objects.all().order_by("id"),
        "areas_de_interesse_possiveis": Area.objects.filter(ativa=True),
        "PFEUser": PFEUser,
        "Professor": Professor,
        "Parceiro": Parceiro,
        "Estudante": Aluno,
    }

    if user.eh_estud:
        context["tipo"] = "estudante"
    elif user.eh_prof:
        context["tipo"] = "professor"
    elif user.eh_parc:
        context["tipo"] = "parceiro"
        if user.parceiro.organizacao:
            context["organizacao_selecionada"] = user.parceiro.organizacao
    elif user.eh_admin:
        if not request.user.eh_admin:
            return HttpResponse("Edição de administrador bloqueada", status=401)
        else:
            context["tipo"] = "professor"  # a principio supondo que seja professor
    else:
        return HttpResponse("Erro com tipo de usuário", status=401)

    context["titulo"] = {"pt": "Edição de Usuário", "en": "Edit User"}

    return render(request, "administracao/cadastra_usuario.html", context)

@login_required
@permission_required("users.altera_professor", raise_exception=True)
def carrega_arquivo(request, dado):
    """Faz o upload de arquivos CSV para o servidor."""

    resource_map = {
        "Alocações": Alocacao,
        "Estudantes": Aluno,
        "Avaliações": Avaliacao2,
        "Areas de Interesse": AreaDeInteresse,
        "Configuração": Configuracao,
        "Disciplinas": Disciplina,
        "Feedbacks": Feedback,
        "Objetivos de Aprendizagem": ObjetivosDeAprendizagem,
        "Opções": Opcao,
        "Organizações": Organizacao,
        "Parceiros": Parceiro,
        "Avaliação de Pares": Pares,
        "Projetos": Projeto,
        "Propostas": Proposta,
        "Usuários": PFEUser,
        "Professores": Professor,
        "Relatos Quinzenais": Relato,
    }

    model_class = resource_map.get(dado, None)

    resource = get_resource(model_class)

    if resource is None:
        return HttpResponseNotFound("<h1>Tipo de dado não reconhecido!</h1>")

    # https://simpleisbetterthancomplex.com/packages/2016/08/11/django-import-export.html
    if request.method == "POST":

        dataset = tablib.Dataset()

        if "arquivo" in request.FILES:
            file_bytes = request.FILES["arquivo"].read()
            # Detecta a codificação
            result = chardet.detect(file_bytes)
            encoding = result["encoding"] or "utf-8"  # fallback para utf-8
            # Divide em linhas já decodificadas
            file_data = file_bytes.decode(encoding, errors="replace")
            file_lines = file_data.splitlines(keepends=False)

            if len(file_lines) < 2:
                return HttpResponseNotFound("<h1>Arquivo de dados está vazio ou só tem cabeçalho!</h1>")

        else:
            return HttpResponseNotFound("<h1>Arquivo não reconhecido!</h1>")

        # Usando as primeiras linhas para detecção de delimitador
        amostra = "\n".join(file_lines[:5])
        try:
            dialect = csv.Sniffer().sniff(amostra, delimiters=";,")
            delimiter = dialect.delimiter
        except Exception:
            # fallback: tenta vírgula, senão ponto e vírgula
            delimiter = ',' if ',' in amostra else ';'

        entradas = ""
        for linha in file_lines:
            linha_limpa = re.sub(f"[^A-Za-z0-9À-ÿ{delimiter} \r\n@._,]+", '', linha)  # Limpa caracteres especiais
            entradas += linha_limpa + "\n"

        if delimiter == ';':
            if delimiter == ';':
                entradas = re.sub(r'(?<=\d),(?=\d)', '.', entradas)  # troca vírgula por ponto em números decimais
            entradas = entradas.replace(';', ',')

        dataset.load(entradas, format="csv")
        dataset.insert_col(0, col=lambda row: None, header="id")

        try:
            result = resource.import_data(dataset, dry_run=True, raise_errors=True, before_import_kwargs={"dry_run": True})
        except ValueError as e:
            context = {
                "area_principal": True,
                "mensagem_erro": {
                    "pt": f"Erro ao importar arquivo: {str(e)}",
                    "en": f"Error importing file: {str(e)}"
                },
            }
            return render(request, "generic_ml.html", context=context)

        if result.has_errors():
            context = {
                "area_principal": True,
                "mensagem_erro": {"pt": f"Erro ao carregar arquivo: {result}", "en": f"Error loading file: {result}"},
            }
            return render(request, "generic_ml.html", context=context)

        resource.import_data(dataset, dry_run=False, collect_failed_rows=True, before_import_kwargs={"dry_run": False})  # importa os dados agora
        
        string_html = {"pt": "", "en": ""}
        if hasattr(resource, "registros"):
            string_html["pt"] = "<b>Importado ({0} registros novos): </b><br>".format(len(resource.registros["novos"]))
            string_html["en"] = "<b>Imported ({0} new records): </b><br>".format(len(resource.registros["novos"]))
            for row_values in resource.registros["novos"]:
                string_html["pt"] += str(row_values) + "<br>"
                string_html["en"] += str(row_values) + "<br>"
            string_html["pt"] += "<br><br><b>Atualizando ({0} registros): </b><br>".format(len(resource.registros["atualizados"]))
            string_html["en"] += "<br><br><b>Updating ({0} records): </b><br>".format(len(resource.registros["atualizados"]))
            for row_values in resource.registros["atualizados"]:
                string_html["pt"] += str(row_values) + "<br>"
                string_html["en"] += str(row_values) + "<br>"
        else:
            string_html["pt"] = "Importado ({0} registros): <br>".format(len(dataset))
            string_html["en"] = "Imported ({0} records): <br>".format(len(dataset))
            for row_values in dataset:
                string_html["pt"] += str(row_values) + "<br>"
                string_html["en"] += str(row_values) + "<br>"
        
        acerta_nomes = reverse("nomes")
        string_html["pt"] += f"<br><br>Para acertar Maiúsculas e Mínúsculas <a href='{acerta_nomes}'>clique aqui</a>"
        string_html["en"] += f"<br><br>To correct Uppercase and Lowercase <a href='{acerta_nomes}'>click here</a>"

        context = {
            "area_principal": True,
            "mensagem": string_html,
        }

        return render(request, "generic_ml.html", context=context)

    context = {
        "titulo": {"pt": "Carregamento de CSV (Comma Separated Values)", "en": "CSV Upload"},
        "campos_permitidos": resource.campos,
    }

    return render(request, "administracao/import.html", context)



@login_required
@transaction.atomic
@permission_required("users.altera_professor", raise_exception=True)
def configurar(request):
    """Definir datas."""
    configuracao = get_object_or_404(Configuracao)

    if request.method == "POST":

        if "periodo_ano" and "periodo_semestre" in request.POST:
    
            try:

                check_values = request.POST.getlist("selection")
                settings.MAINTENANCE_MODE = 1 if "manutencao" in check_values else 0
                
                configuracao.ano = int(request.POST["periodo_ano"])
                configuracao.semestre = int(request.POST["periodo_semestre"])
                configuracao.prazo_avaliar = int(request.POST["prazo_avaliar"])
                configuracao.prazo_avaliar_banca = int(request.POST["prazo_avaliar_banca"])

                configuracao.coordenacao = get_object_or_404(Administrador,
                                                             pk=int(request.POST["coordenacao"]))

                configuracao.coordenacao.nome_para_certificados = request.POST["nome_para_certificados"]
                if "assinatura" in request.FILES:
                    assinatura = simple_upload(request.FILES["assinatura"],
                                                path=get_upload_path(configuracao, ""))
                    configuracao.coordenacao.assinatura = assinatura[len(settings.MEDIA_URL):]

                configuracao.operacao = get_object_or_404(PFEUser, pk=int(request.POST["operacao"]))
                configuracao.tecnico = get_object_or_404(PFEUser, pk=int(request.POST["tecnico"]))
                configuracao.contatos = get_object_or_404(PFEUser, pk=int(request.POST["contatos"]))
                configuracao.prof_auxiliar = get_object_or_404(PFEUser, pk=int(request.POST["prof_auxiliar"]))

                configuracao.coordenacao.save()
                configuracao.save()
                context = {
                    "area_principal": True,
                    "mensagem": {"pt": "Dados atualizados.", "en": "Data updated."},
                }
                return render(request, "generic_ml.html", context=context)
            except (ValueError, OverflowError, MultiValueDictKeyError):
                return HttpResponse("Algum erro não identificado.", status=401)
        else:
            return HttpResponse("Algum erro ao passar parâmetros.", status=401)
    

    # PFEUsers Admin e que são parceiros do próprio Insper
    organizacao = Organizacao.objects.get(nome="Insper")
    funcionarios_insper = PFEUser.objects.filter(parceiro__organizacao=organizacao)
    operacionalizadores = PFEUser.objects.filter(tipo_de_usuario=4) | funcionarios_insper

    context = {
        "titulo": {"pt": "Configuração do Sistema", "en": "System Configuration"},
        "configuracao": configuracao,
        "administradores": Administrador.objects.all(),
        "administrador": Administrador,
        "operacionalizadores": operacionalizadores,
        "manutencao": settings.MAINTENANCE_MODE,
    }

    return render(request, "administracao/configurar.html", context)


@login_required
@permission_required("users.view_administrador", raise_exception=True)
def desbloquear_usuarios(request):
    """Desbloqueia todos os usuários."""
    usuario_sem_acesso(request, (4,)) # Soh Admin
    axes.utils.reset()
    return redirect("/administracao/bloqueados/")


@login_required
@permission_required("users.view_administrador", raise_exception=True)
def exportar(request):
    """Exporta dados."""

    resource_map = {
        "Alocações": Alocacao,
        "Estudantes": Aluno,
        "Avaliações": Avaliacao2,
        "Areas de Interesse": AreaDeInteresse,
        "Configuração": Configuracao,
        "Disciplinas": Disciplina,
        "Feedbacks": Feedback,
        "Objetivos de Aprendizagem": ObjetivosDeAprendizagem,
        "Opções": Opcao,
        "Organizações": Organizacao,
        "Parceiros": Parceiro,
        "Avaliação de Pares": Pares,
        "Projetos": Projeto,
        "Propostas": Proposta,
        "Usuários": PFEUser,
        "Professores": Professor,
        "Relatos Quinzenais": Relato,
    }
    
    if request.method == "POST":
        if not request.user.has_perm("users.change_administrador"):  # Um pouco mais restritivo por segurança
            return HttpResponse("Usuário sem privilégios de administrador.", status=403)

        periodo = ""
        if "edicao" in request.POST and "dados" in request.POST and "formato" in request.POST:
            edicao = request.POST["edicao"]
            if edicao != "todas":
                ano, semestre = map(int, edicao.split('.'))
                periodo = f"_{ano}_{semestre}"
        else:
            return HttpResponse("Erro")

        formato = request.POST["formato"].lower()

        if formato == "json":
            livro = {}
        else:
            databook = tablib.Databook()

        modelo = None
        dados = request.POST.getlist("dados")
        for dado in dados:
            nome = re.sub(r'[^\w\-]', '', dado.strip().lower().replace(" ", "_"))
            if modelo is None:
                modelo = nome
            else:
                modelo += "_" + nome

            model_class = resource_map.get(dado, None)

            if model_class is None:
                raise ValueError(f"Modelo '{dado}' não encontrado.")
            
            campos = request.POST.getlist(dado)
           
            resource = get_resource(model_class, campos)
            if resource is None:
                mensagem_erro = {
                    "pt": "Chamada irregular: Base de dados desconhecida = " + modelo,
                    "en": "Irregular call: Unknown database = " + modelo,
                }
                context = {
                    "area_principal": True,
                    "mensagem_erro": mensagem_erro,
                }
                return render(request, "generic_ml.html", context=context)
        
            if edicao != "todas":
                queryset = get_queryset(resource, model_class, ano, semestre)
                dataset = resource.export(queryset)
            else:
                dataset = resource.export()
                
            if formato == "json":
                if len(nome) > 1:
                    livro[nome] = dataset.dict
                else:
                    livro = dataset.dict
            else:
                dataset.title = nome
                databook.add_sheet(dataset)

        def data_default(obj):
            if isinstance(obj, Decimal):
                return float(obj)
            raise TypeError
        
        if formato in ("xls", "xlsx"):
            formato = "xlsx"
            response = HttpResponse(databook.export("xlsx"), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        elif formato == "json":
            response = HttpResponse(json.dumps(livro, default=data_default, indent=2, ensure_ascii=False), content_type="application/json")
        elif formato == "csv":
            response = HttpResponse(dataset.export("csv"), content_type="text/csv")
        else:
            return HttpResponse("Erro")
        response["Content-Disposition"] = 'attachment; filename="'+modelo+periodo+'.'+formato+'"'
        return response

    resource_fields = {}
    for nome, model in resource_map.items():
        field_names = [
            field.name for field in model._meta.get_fields()
            if (field.concrete and not field.many_to_many)  # and not field.auto_created
        ]
        resource_fields[nome] = field_names


    context = {
        "titulo": {"pt": "Exportar Dados", "en": "Export Data"},
        "resource_map": resource_map,
        "resource_fields": resource_fields,
        "edicoes": get_edicoes(Aluno)[0],
      }
    return render(request, "administracao/exportar.html", context=context)


@login_required
@permission_required("users.view_administrador", raise_exception=True)
def relatorios(request):
    """gera relatorio dos dados."""

    relatorios = [
        ("Propostas Completas", "propostas"),
        ("Propostas Simples", "propostas_s"),
        ("Projetos", "projetos"),
        ("Estudantes", "estudantes"),
        ("Feedbacks", "feedbacks"),
        ("Avaliação de Pares", "pares"),
        ("Códigos Conduta Projetos", "codigo_conduta_proj"),
    ]

    context = {
        "titulo": {"pt": "Gera Relatórios", "en": "Reports"},
        "relatorios": relatorios,
        "edicoes": get_edicoes(Aluno)[0],
      }
    return render(request, "administracao/relatorios.html", context=context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
@transaction.atomic
def propor(request):
    """Gera pré-alocações para a próxima edição usando programação inteira."""
    if request.headers.get("X-Requested-With") != "XMLHttpRequest" or request.method != "POST":
        return HttpResponseNotFound("Requisição inválida.")
    if not request.user.eh_admin:
        return HttpResponse("Usuário sem privilégios de administrador.", status=403)

    configuracao = get_object_or_404(Configuracao.objects.select_for_update())
    ano, semestre = adianta_semestre_conf(configuracao)
    alunos = list(Aluno.objects.filter(
        ano=ano, semestre=semestre, trancado=False,
    ).only("user", "cr", "curso2", "pre_alocacao").order_by("pk"))
    propostas = list(Proposta.objects.filter(ano=ano, semestre=semestre, disponivel=True)
                     .only("pk").order_by("pk").prefetch_related(
                         "perfil1", "perfil2", "perfil3", "perfil4", "areadeinteresse_set",
                     ))

    try:
        resultado = otimizar_grupos(alunos, propostas)
    except ErroOtimizacao:
        logger.exception("Falha ao otimizar os grupos de %s.%s", ano, semestre)
        return JsonResponse({"atualizado": False}, status=503)

    alterados = []
    for aluno in alunos:
        proposta_id = resultado.alocacoes.get(aluno.pk)
        if aluno.pre_alocacao_id != proposta_id:
            aluno.pre_alocacao_id = proposta_id
            alterados.append(aluno)
    Aluno.objects.bulk_update(alterados, ["pre_alocacao"])

    return JsonResponse({
        "atualizado": True,
        "alocados": len(resultado.alocacoes),
        "pendentes": len(alunos) - len(resultado.alocacoes),
        "grupos": len(set(resultado.alocacoes.values())),
        "otimo": resultado.otimo,
    })


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def propor_OLD(request):
    """Monta grupos automaticamente com base na seleção de interesse dos estudantes."""

    if request.headers.get("X-Requested-With") != "XMLHttpRequest" or request.method != "POST": # Ajax check
        return HttpResponseNotFound("Requisição inválida.")
    
    otimizar = True

    configuracao = get_object_or_404(Configuracao)
    ano = configuracao.ano
    semestre = configuracao.semestre
    ano, semestre = adianta_semestre(ano, semestre)

    propostas = ordena_propostas(otimizar, ano, semestre)

    alunos = Aluno.objects.filter(user__tipo_de_usuario=1).\
        filter(ano=ano, semestre=semestre, trancado=False).\
        order_by(Lower("user__first_name"), Lower("user__last_name"))
    
    # Calcula média dos CRs
    media_cr = 0
    for aluno in alunos:
        media_cr += aluno.cr
    media_cr /= len(alunos)

    # checa para empresas repetidas, para colocar um número para cada uma
    repetidas = {}
    for proposta in propostas:
        if proposta.organizacao:
            if proposta.organizacao.sigla in repetidas:
                repetidas[proposta.organizacao.sigla] += 1
            else:
                repetidas[proposta.organizacao.sigla] = 0
        else:
            if proposta.nome_organizacao in repetidas:
                repetidas[proposta.nome_organizacao] += 1
            else:
                repetidas[proposta.nome_organizacao] = 0
    repetidas_limpa = {}
    for repetida in repetidas:
        if repetidas[repetida] != 0:  # tira zerados
            repetidas_limpa[repetida] = repetidas[repetida]
    proposta_indice = {}
    for proposta in reversed(propostas):
        if proposta.organizacao:
            if proposta.organizacao.sigla in repetidas_limpa:
                proposta_indice[proposta.id] = \
                    repetidas_limpa[proposta.organizacao.sigla] + 1
                repetidas_limpa[proposta.organizacao.sigla] -= 1
        else:
            if proposta.nome_organizacao in repetidas_limpa:
                proposta_indice[proposta.id] = \
                    repetidas_limpa[proposta.nome_organizacao] + 1
                repetidas_limpa[proposta.nome_organizacao] -= 1

    def pega_opcoes(alunos, propostas):
        opcoes = []
        for aluno in alunos:
            opcoes_aluno = []
            for proposta in propostas:
                opcao = Opcao.objects.filter(aluno=aluno, proposta=proposta).last()
                if opcao:
                    opcoes_aluno.append(opcao)
                else:
                    opcoes_aluno.append(None)
            opcoes.append(opcoes_aluno)
        return opcoes

    opcoes = pega_opcoes(alunos, propostas)

    def calcula_qtd(opcoes, propostas, alunos):
        finish = True
        qtd = []
        for count, proposta in enumerate(propostas):
            tmp = 0
            for linha in range(len(alunos)):
                pre = alunos[linha].pre_alocacao
                if pre:
                    if pre == proposta:
                        tmp += 1
                else:
                    optmp = Opcao.objects.filter(aluno=alunos[linha], prioridade=1).last()
                    if optmp and optmp.proposta == proposta:
                        tmp += 1
            # Somente grupos de 3 ou 4 ou proposta sem ninguem
            if tmp != 4 or tmp != 3 or tmp != 0:
                finish = False
            qtd.append(tmp)
        return qtd, finish

    qtd, finish = calcula_qtd(opcoes, propostas, alunos)

    user = request.user
    if otimizar:  # Quer dizer que é um POST
        if not user.eh_admin:  # admin
            return HttpResponse("Usuário sem privilégios de administrador.", status=403)

        ordem_propostas = {}
        contador = 0
        for proposta in propostas:
            ordem_propostas[proposta.id] = contador
            contador += 1

        # Removendo propostas com menos de 3 estudantes (prioridade <= 5)
        soma = []
        for count, proposta in enumerate(propostas):
            tmp = 0
            for linha in range(len(alunos)):
                opcao = opcoes[linha][count] 
                if opcao and opcao.prioridade <= 5:
                    tmp += 1
            soma.append(tmp)
        idx = None
        for count, proposta in enumerate(propostas):
            if soma[count] < 3:
                idx = count
                break
        propostas = propostas[:idx]
        for linha in range(len(alunos)):
            opcoes[linha] = opcoes[linha][:idx] 
        soma = soma[:idx]
    
        # Se estudante foi e voltou em um grupo, não mudar mais
        pula_estudante = {}

        # Pre alocando todos nas suas primeiras opções
        for aluno in alunos:
            tmp_prioridade = 9999
            tmp_proposta = None
            for proposta in propostas:
                opcao = Opcao.objects.filter(aluno=aluno, proposta=proposta).last()
                if opcao and opcao.prioridade < tmp_prioridade:
                    tmp_proposta = proposta
                    tmp_prioridade = opcao.prioridade
            if tmp_prioridade < 9999:
                aluno.pre_alocacao = tmp_proposta
                aluno.save()
            else:
                pula_estudante[aluno]=0  # Todas as opções de {aluno} são inviáveis.

        reduz = 1
        contador = 0
        while not finish:
            
            trocou = False

            for count, proposta in enumerate(propostas):
                if qtd[count] == reduz:
                    troca = None
                    for linha in range(len(alunos)):
                        opcao = opcoes[linha][count]
                        if opcao and (opcao.prioridade <= 10) and (opcao.aluno.pre_alocacao != proposta):
                            op_qtd = qtd[ordem_propostas[opcao.aluno.pre_alocacao.id]]
                            if (opcao.aluno not in pula_estudante) or (opcao.prioridade < pula_estudante[opcao.aluno]):
                                if (3 > op_qtd) or (4 < op_qtd):
                                    if (not troca):
                                        troca = opcao
                                    elif (opcao.prioridade < troca.prioridade):
                                        troca = opcao
                                    elif (opcao.prioridade == troca.prioridade) and (opcao.aluno.cr < troca.aluno.cr):
                                        troca = opcao
                    if troca:
                        trocou = True
                        aluno = Aluno.objects.get(pk=troca.aluno.pk)
                        antiga_opcao = Opcao.objects.filter(aluno=aluno, proposta=aluno.pre_alocacao).last()
                        if troca.prioridade < antiga_opcao.prioridade:
                            pula_estudante[aluno]=troca.prioridade
                        Aluno.objects.filter(pk=troca.aluno.pk).update(pre_alocacao=troca.proposta)
                        reduz = 1 # Volta a busca do começo sempre que há alguma troca
                        break

            alunos = Aluno.objects.filter(ano=ano, semestre=semestre, trancado=False).\
                order_by(Lower("user__first_name"), Lower("user__last_name"))

            opcoes = pega_opcoes(alunos, propostas)
            qtd, finish = calcula_qtd(opcoes, propostas, alunos)

            if not trocou:
                reduz += 1
                if reduz == 4:
                    break

            # Para evitar travar totalmente
            contador += 1
            if contador > 50:
                #"ESTOUROU"
                break

    return JsonResponse({"atualizado": True,})



def _carregar_detalhes_grupos(propostas, estudantes):
    """Carrega em lote as opções, os perfis e os dados exibidos nos tooltips."""
    prefetch_related_objects(
        propostas, "perfil1", "perfil2", "perfil3", "perfil4",
        Prefetch("recomendada_set", queryset=Recomendada.objects.select_related("disciplina")),
        Prefetch("opcao_set", queryset=Opcao.objects.select_related("aluno__user", "aluno__curso2")),
    )
    alunos_por_id = {aluno.pk: aluno for aluno in estudantes}
    for proposta in propostas:
        for opcao in proposta.opcao_set.all():
            if opcao.aluno_id is not None:
                opcao.aluno = alunos_por_id.setdefault(opcao.aluno_id, opcao.aluno)

    ultima_proposta = {}
    historico = Alocacao.objects.filter(aluno_id__in=alunos_por_id).order_by(
        "projeto__ano", "projeto__semestre", "pk",
    ).values_list("aluno_id", "projeto__proposta_id", "projeto__ano", "projeto__semestre", "projeto__avancado_id")
    reprovados = set()
    for aluno_id, proposta_id, ano, semestre, avancado_id in historico:
        ultima_proposta[aluno_id] = proposta_id
        aluno = alunos_por_id[aluno_id]
        if avancado_id is None and ano is not None and aluno.ano is not None and (
            ano < aluno.ano or (ano == aluno.ano and semestre == 1 and aluno.semestre != 1)
        ):
            reprovados.add(aluno_id)
    for aluno in alunos_por_id.values():
        aluno.reprovado_no_painel = aluno.pk in reprovados

    areas_propostas = defaultdict(list)
    areas_alunos = defaultdict(Counter)
    areas = AreaDeInteresse.objects.filter(
        Q(proposta_id__in=[proposta.pk for proposta in propostas]) |
        Q(usuario_id__in={aluno.user_id for aluno in alunos_por_id.values()}),
    ).values_list("proposta_id", "usuario_id", "area_id")
    for proposta_id, usuario_id, area_id in areas:
        if proposta_id is not None:
            areas_propostas[proposta_id].append(area_id)
        if usuario_id is not None and area_id is not None:
            areas_alunos[usuario_id][area_id] += 1

    escolhas = defaultdict(dict)
    for proposta in propostas:
        areas_proposta = areas_propostas[proposta.pk]
        areas_distintas = set(areas_proposta)
        for opcao in proposta.opcao_set.all():
            if opcao.aluno_id is None:
                continue
            comuns = sum(areas_alunos[opcao.aluno.user_id][area] for area in areas_distintas)
            opcao.aderencia = (100 * comuns) // len(areas_proposta) if areas_proposta else 0
            opcao.tem_alocacao = opcao.aluno_id in ultima_proposta
            opcao.alocado_na_proposta = ultima_proposta.get(opcao.aluno_id) == proposta.pk
            if opcao.prioridade > 0:
                por_proposta = escolhas[opcao.aluno_id]
                anterior = por_proposta.get(proposta.pk)
                if anterior is None or (opcao.prioridade, opcao.pk) < (anterior.prioridade, anterior.pk):
                    por_proposta[proposta.pk] = opcao
    return escolhas


@login_required
@transaction.atomic
@permission_required("users.altera_professor", raise_exception=True)
def montar_grupos(request):
    """Montar grupos para projetos."""
    editar = request.method == "POST" and request.user.eh_admin
    configuracoes = Configuracao.objects.select_for_update() if editar else Configuracao.objects.all()
    configuracao = get_object_or_404(configuracoes)
    ano, semestre = adianta_semestre_conf(configuracao)
    propostas = list(Proposta.objects.filter(ano=ano, semestre=semestre, disponivel=True)
                     .select_related("organizacao__segmento")
                     .order_by(Lower("organizacao__nome")))
    propostas_ids = {proposta.pk for proposta in propostas}
    estudantes = Aluno.objects.filter(trancado=False, ano=ano, semestre=semestre)
    if editar and "limpar" in request.POST:
        primeira_opcao = Opcao.objects.filter(
            aluno_id=OuterRef("pk"), proposta_id__in=propostas_ids, prioridade=1,
        ).order_by("pk").values("proposta_id")[:1]
        estudantes.update(pre_alocacao=Subquery(primeira_opcao))
        return redirect("montar_grupos")

    estudantes = list(estudantes.select_related("user", "curso2")
                      .order_by(Lower("user__first_name"), Lower("user__last_name")))
    grupos = defaultdict(list)
    for estudante in estudantes:
        if estudante.pre_alocacao_id in propostas_ids:
            grupos[estudante.pre_alocacao_id].append(estudante)

    mensagem_aviso = {}
    mensagem = ""
    confirmar_grupos_desbalanceados = False
    if editar and "fechar" in request.POST:
        confirmar_grupos_desbalanceados = (
            request.POST["fechar"] != "confirmado"
            and any(len(grupo) not in (3, 4) for grupo in grupos.values())
        )
        if not confirmar_grupos_desbalanceados:
            for proposta in propostas:
                alocados = grupos.get(proposta.pk)
                if alocados:  # pelo menos um estudante no projeto
                    try:
                        projeto = Projeto.objects.get(proposta=proposta, avancado=None)
                    except Projeto.DoesNotExist:
                        projeto = Projeto(proposta=proposta)

                    projeto.ano = proposta.ano
                    projeto.semestre = proposta.semestre

                    projeto.save()

                    alocacoes = Alocacao.objects.filter(projeto=projeto)
                    for alocacao in alocacoes:  # Apaga todas alocacoes que não tiverem nota
                        avals = list(Avaliacao2.objects.filter(alocacao=alocacao))
                        if not avals:
                            alocacao.delete()
                        else:
                            mensagem += "- "+str(alocacao.aluno)+"\n"

                    for estudante in alocados:  # alocando estudantes no projeto
                        alocacao = Alocacao(projeto=projeto, aluno=estudante)
                        alocacao.save()

                else:
                    projetos = Projeto.objects.filter(proposta=proposta, avancado=None)
                    if not projetos:
                        continue

                    for projeto in projetos:
                        alocacoes = Alocacao.objects.filter(projeto=projeto)
                        for alocacao in alocacoes:  # Apaga todas alocacoes que não tiverem nota
                            alocacao.delete()

                        projeto.delete()

            if mensagem:
                request.session["mensagem"] = "Estudantes possuiam alocações com notas:\n" + mensagem

            return redirect("/administracao/selecionar_orientadores/")

    if not request.user.eh_admin:
        mensagem_aviso = {
            "pt": "Sua conta pode editar a tela para simular a montagem dos grupos.",
            "en": "Your account can edit the board to simulate group assignments.",
        }

    escolhas = _carregar_detalhes_grupos(propostas, estudantes)
    cartoes = defaultdict(list)
    for estudante in estudantes:
        proposta_id = estudante.pre_alocacao_id if estudante.pre_alocacao_id in propostas_ids else None
        opcoes = sorted(escolhas[estudante.pk].values(), key=lambda opcao: (opcao.prioridade, opcao.pk))
        cartoes[proposta_id].append((estudante, opcoes))
    for proposta in propostas:
        proposta.cartoes_estudantes = sorted(cartoes[proposta.pk], key=lambda cartao: -cartao[0].cr)

    context = {
        "titulo": { "pt": "Planejamento de Grupos por Proposta", "en": "Planning Groups by Proposal" },
        "mensagem_aviso": mensagem_aviso,
        "confirmar_grupos_desbalanceados": confirmar_grupos_desbalanceados,
        "configuracao": configuracao,
        "propostas": propostas,
        "estudantes_sem_proposta": cartoes[None],
        "cursos": Curso.objects.filter(curso_do_capstone=True).order_by("id"),
        "cores_opcoes": Estrutura.loads(nome="Cores Opcoes"),
    }

    return render(request, "administracao/montar_grupos.html", context=context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def selecionar_orientadores(request):
    """Selecionar Orientadores para os Projetos."""

    mensagem = request.session["mensagem"] if "mensagem" in request.session else ""
    if request.user.tipo_de_usuario != 4:  # Checa se usuário é administrador
        mensagem += "Sua conta não é de administrador, você pode mexer na tela, contudo suas modificações não serão salvas."

    ano, semestre = adianta_semestre_conf(get_object_or_404(Configuracao))

    context = {
        "titulo": { "pt": "Selecionar Orientadores para os Projetos", "en": "Select Advisors for Projects" },
        "mensagem_aviso": {"pt": mensagem, "en": mensagem},
        "projetos": Projeto.objects.filter(ano=ano, semestre=semestre),
        "orientadores": PFEUser.objects.filter(tipo_de_usuario__in=[2, 4])  #2prof 4adm,
    }

    return render(request, "administracao/selecionar_orientadores.html", context=context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def fechar_conexoes(request):
    """Fechar conexões com Organizações."""
    
    mensagem = request.session["mensagem"] if "mensagem" in request.session else ""
    if request.user.tipo_de_usuario != 4:  # Checa se usuário é administrador
        mensagem += "Sua conta não é de administrador, você pode mexer na tela, contudo suas modificações não serão salvas."

    ano, semestre = adianta_semestre_conf(get_object_or_404(Configuracao))

    conexoes_anteriores = Conexao.objects.filter(
        Q(projeto__ano__lt=ano) | Q(projeto__ano=ano, projeto__semestre__lt=semestre),
        Q(gestor_responsavel=True) | Q(mentor_tecnico=True) | Q(recursos_humanos=True),
        projeto__ano__gt=0,
        projeto__semestre__gt=0,
    ).select_related("projeto__proposta").only(
        "parceiro_id", "gestor_responsavel", "mentor_tecnico", "recursos_humanos",
        "projeto__ano", "projeto__semestre", "projeto__titulo_final", "projeto__proposta__titulo",
    ).order_by("-projeto__ano", "-projeto__semestre", "-projeto_id")

    context = {
        "titulo": { "pt": "Fechar Conexões com Organizações", "en": "Close Connections with Organizations" },
        "mensagem_aviso": {"pt": mensagem, "en": mensagem},
        "projetos": Projeto.objects.filter(ano=ano, semestre=semestre)
        .select_related("proposta__organizacao")
        .prefetch_related(
            "conexao_set", "proposta__organizacao__parceiro_set__user",
            Prefetch("proposta__organizacao__parceiro_set__conexao_set", queryset=conexoes_anteriores, to_attr="conexoes_anteriores"),
        ),
    }

    return render(request, "administracao/fechar_conexoes.html", context=context)


@login_required
@transaction.atomic
@permission_required("users.altera_professor", raise_exception=True)
def pre_alocar_estudante(request):
    """Ajax para pre-alocar estudates em propostas."""
    if request.headers.get("X-Requested-With") != "XMLHttpRequest":
        return JsonResponse({"atualizado": False, "erro": "Requisição inválida."}, status=400)

    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])

    if request.user.eh_admin:  # admin

        estudante = request.POST.get("estudante", None)
        if not estudante or not estudante.startswith("estudante"):
            return JsonResponse({"atualizado": False, "erro": "Estudante inválido."}, status=400)
        estudante_id = estudante[len("estudante"):]
        if not estudante_id.isdigit():
            return JsonResponse({"atualizado": False, "erro": "Estudante inválido."}, status=400)
        estudante_id = int(estudante_id)
        configuracao = get_object_or_404(Configuracao.objects.select_for_update())
        ano, semestre = adianta_semestre_conf(configuracao)
        estudante = get_object_or_404(
            Aluno.objects.select_related("pre_alocacao"),
            id=estudante_id, ano=ano, semestre=semestre, trancado=False,
        )

        origem = request.POST.get("origem")
        if origem is not None:
            atual = estudante.pre_alocacao
            origem_atual = "proposta_vazia"
            if atual and atual.disponivel and (atual.ano, atual.semestre) == (ano, semestre):
                origem_atual = "proposta{}".format(atual.pk)
            if origem != origem_atual:
                return JsonResponse({"atualizado": False, "conflito": True}, status=409)

        proposta = request.POST.get("proposta", None)
        proposta_obj = None
        if proposta != "proposta_vazia":
            if not proposta or not proposta.startswith("proposta") or not proposta[len("proposta"):].isdigit():
                return JsonResponse({"atualizado": False, "erro": "Proposta inválida."}, status=400)
            proposta_obj = get_object_or_404(
                Proposta, id=int(proposta[len("proposta"):]), ano=ano, semestre=semestre, disponivel=True,
            )

        estudante.pre_alocacao = proposta_obj
        estudante.save(update_fields=["pre_alocacao"])

    elif request.user.eh_prof:  # professor
        pass  # atualizações não serão salvas

    else:
        return HttpResponseNotFound("<h1>Usuário sem privilérios!</h1>")

    return JsonResponse({"atualizado": request.user.eh_admin,})


@login_required
@transaction.atomic
@permission_required("users.altera_professor", raise_exception=True)
def estrela_estudante(request):
    """Ajax para informar que alocação de estudate pode ter algum ponto de observação."""
    if request.headers.get("X-Requested-With") != "XMLHttpRequest":
        return JsonResponse({"atualizado": False, "erro": "Requisição inválida."}, status=400)

    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])

    if request.user.eh_admin:

        estudante_id = request.POST.get("estudante", None)
        if not estudante_id or not str(estudante_id).isdigit():
            return JsonResponse({"atualizado": False, "erro": "Estudante inválido."}, status=400)
        estudante = get_object_or_404(Aluno, id=estudante_id)

        estado = request.POST.get("estado", "false") == "true"
        estudante.estrela = estado
        estudante.save(update_fields=["estrela"])

    elif request.user.eh_prof:
        pass  # atualizações não serão salvas

    else:
        return HttpResponseNotFound("<h1>Usuário sem privilérios!</h1>")

    return JsonResponse({"atualizado": request.user.eh_admin,})


@login_required
@transaction.atomic
@permission_required("users.altera_professor", raise_exception=True)
def definir_orientador(request):
    """Ajax para definir orientadores de projetos."""
    
    if request.user.eh_admin:  # Código só se usuário é administrador

        orientador_get = request.POST.get("orientador", None)
        orientador_id = int(orientador_get[len("orientador"):]) if orientador_get else None
        orientador = get_object_or_404(Professor, user_id=orientador_id) if orientador_id else None

        projeto_get = request.POST.get("projeto", None)        
        projeto_id = int(projeto_get[len("projeto"):]) if projeto_get else None
        projeto = get_object_or_404(Projeto, id=projeto_id)

        projeto.orientador = orientador
        projeto.save()

    elif request.user.eh_prof:  # professor
        pass  # atualizações não serão salvas

    else:
        return HttpResponseNotFound("<h1>Usuário sem privilérios!</h1>")

    return JsonResponse({"atualizado": True,})


@login_required
@transaction.atomic
@permission_required("users.altera_professor", raise_exception=True)
def excluir_disciplina(request):
    """Remove Disciplina Recomendada."""
    
    if request.headers.get("X-Requested-With") != "XMLHttpRequest" or request.method != "POST": # Ajax check
        return JsonResponse({"atualizado": False,"error": "Requisição inválida"}, status=400)
    
    disciplina_id = request.POST.get("disciplina_id")
    if not disciplina_id:
        return JsonResponse({"atualizado": False,"error": "ID da disciplina não fornecido"}, status=400)

    try:
        instance = Disciplina.objects.get(id=disciplina_id)
        instance.delete()
    except Disciplina.DoesNotExist:
        return JsonResponse({"atualizado": False,"error": "Disciplina não encontrada"}, status=404)

    return JsonResponse({"atualizado": True})


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def relatorio(request, modelo, formato):
    """Gera relatorios em html e PDF."""
    context = {
        "titulo": {"pt": "Relatório", "en": "Report"},
        "areas_de_interesse_possiveis": Area.objects.filter(ativa=True),
        }

    edicao = request.GET.get("edicao", None)
    if edicao and edicao != "todas":
        ano, semestre = map(int, edicao.split('.'))
    else:
        edicao = None

    context["edicao"] = edicao

    if modelo == "propostas":
        if edicao:
            context["propostas"] = Proposta.objects.filter(ano=ano, semestre=semestre, disponivel=True)
        else:
            context["propostas"] = Proposta.objects.all(disponivel=True)
        arquivo = "administracao/relatorio_propostas.html"

    elif modelo == "propostas_s":
        if edicao:
            context["propostas"] = Proposta.objects.filter(ano=ano, semestre=semestre, disponivel=True)
        else:
            context["propostas"] = Proposta.objects.all(disponivel=True)
        arquivo = "administracao/relatorio_propostas_simples.html"

    elif modelo == "projetos":
        if edicao:
            context["projetos"] = Projeto.objects.filter(ano=ano, semestre=semestre)
        else:
            context["projetos"] = Projeto.objects.all()
        arquivo = "administracao/relatorio_projetos.html"

    elif modelo == "estudantes" or modelo == "alunos":
        if edicao:
            context["alunos"] = Aluno.objects.filter(ano=ano, semestre=semestre)
        else:
            context["alunos"] = Aluno.objects.all()
        arquivo = "administracao/relatorio_alunos.html"

    elif modelo == "feedbacks":
        context["feedbacks"] = Feedback.objects.all()
        arquivo = "administracao/relatorio_feedbacks.html"

    elif modelo == "pares":
        if edicao:
            projetos = Projeto.objects.filter(ano=ano, semestre=semestre)
        else:
            projetos = Projeto.objects.all()

        colegas = []
        for projeto in projetos:
            colegas.append(get_pares_colegas(projeto))

        context["proj_pares"] = zip(projetos, colegas)
        context["FeedbackPares"] = FeedbackPares
        
        context["entregas"] = [resposta[1] for resposta in Pares.TIPO_ENTREGA]
        context["iniciativas"] = [resposta[1] for resposta in Pares.TIPO_INICIATIVA]
        context["comunicacoes"] = [resposta[1] for resposta in Pares.TIPO_COMUNICACAO]
        arquivo = "administracao/relatorio_pares.html"

    elif modelo == "codigo_conduta_proj":
        context["perguntas_codigo_conduta"] = Estrutura.loads(nome="Código de Conduta do Grupo")
        codigo_condutas = CodigoConduta.objects.filter(content_type=ContentType.objects.get_for_model(Projeto))
        respostas_condutas = []
        for codigo_conduta in codigo_condutas:
            r = json.loads(codigo_conduta.codigo_conduta)
            r["projeto"] = Projeto.objects.get(id=codigo_conduta.object_id)
            respostas_condutas.append(r)
        context["respostas_condutas"] = respostas_condutas
        arquivo = "administracao/relatorio_codigo_conduta_proj.html"

    else:
        mensagem_erro = {
            "pt": "Chamada irregular: Base de dados desconhecida = " + modelo,
            "en": "Irregular call: Unknown database = " + modelo,
        }
        context = {
            "area_principal": True,
            "mensagem_erro": mensagem_erro,
        }
        return render(request, "generic_ml.html", context=context)

    if formato in ("html", "HTML"):
        return render(request, arquivo, context)

    if formato in ("pdf", "PDF"):
        pdf = render_to_pdf(arquivo, context)
        return HttpResponse(pdf.getvalue(), content_type="application/pdf")

    if formato in ("xlsx", "XLSX"):
        # Exportação especial para projetos em Excel
        if modelo == "projetos":
            arquivo_excel = export_relatorio_projetos_xlsx(context.get("projetos", []), edicao)
            response = HttpResponse(
                arquivo_excel.getvalue(),
                content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
            response['Content-Disposition'] = 'attachment; filename="relatorio_projetos.xlsx"'
            return response

    return HttpResponse("Algum erro não identificado.", status=401)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def logs_django_admin(request, dias=30):
    """Alguns logs de Admin."""
    usuario_sem_acesso(request, (4,)) # Soh Adm

    thirty_days_ago = timezone.now() - datetime.timedelta(days=dias)
    message = "As seguintes alterações foram realizadas pela interface de administrador:<br>"
    message += "(mostrando os últimos " + str(dias) + " dias)<br><br>"
    for log in LogEntry.objects.filter(action_time__gte=thirty_days_ago):
        message += "&bull; " + str(log.user) + " [" + str(log.action_time) + "]: " + str(log)+"<br>\n"

    message += "<br><a href=' " + str(dias+30) + "'>Mostrar último " + str(dias+30) + " dias</a>"
    
    return HttpResponse(message)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def tarefas_agendadas(request):
    """Tarefas agendadas."""
    usuario_sem_acesso(request, (4,)) # Soh Adm

    active_tasks = {}
    reserved_tasks = {}
    scheduled_tasks = {}

    try:
        inspector = celery_app.control.inspect(timeout=2)
        active_tasks = inspector.active() or {}
        reserved_tasks = inspector.reserved() or {}
        scheduled_tasks = inspector.scheduled() or {}
    except Exception as exc:  # defensivo contra queda do broker/worker
        logger.warning("Falha ao consultar tarefas do Celery: %s", exc)

    agora = datetime.datetime.now()
    context = {
        "titulo": { "pt": "Tarefas Agendadas", "en": "Scheduled Tasks" },
        "agora": agora,
        "active_tasks": active_tasks,
        "reserved_tasks": reserved_tasks,
        "scheduled_tasks": scheduled_tasks,
    }
    return render(request, "administracao/tarefas_agendadas.html", context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def lista_git(request):
    """Lista todos os repositórios do GitHub na conta do PFE/Capstone."""
    if request.method == "POST":
        for projeto in Projeto.objects.all():
            backup_github(projeto)
        context = {
            "voltar": True,
            "area_principal": True,
            "mensagem": {"pt": "Backup realizado.", "en": "Backup completed."},
        }
        return render(request, "generic_ml.html", context=context)

    #REPOS_URL = f"https://api.github.com/orgs/pfeinsper/repos"
    headers = {"Authorization": f"token {settings.GITHUB_TOKEN}"}
    repositorios = []
    for projeto in Projeto.objects.all():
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
        "titulo": { "pt": "Lista Repositórios do GitHub", "en": "GitHub Repositories List" },
        "repositorios": repositorios,
    }
    
    return render(request, "administracao/lista_git.html", context)


@login_required
@permission_required("users.view_administrador", raise_exception=True)
def versoes_sistema(request):
    """Mostra versões do sistema."""

    versoes = {}
    versoes["Python"] = sys.version  # Retrieve Python version
    versoes["Django"] = django.get_version()  # Retrieve Django version
    versoes["Celery"] = celery.__version__  # Retrieve Celery version
    
    # Retrieve PostgreSQL version
    with connection.cursor() as cursor:
        cursor.execute("SELECT version();")
        versoes["Postgres"] = cursor.fetchone()[0]

    pacotes = {dist.project_name: dist.version for dist in pkg_resources.working_set}
    pacotes = dict(sorted(pacotes.items()))

    # show the environment that the server is running on
    versoes["Usuário"] = os.environ.get("USER", "Não definido")
    versoes["Diretório base"] = os.environ.get("PWD", "Não definido")
    
    # Get the virtual environment name
    venv_path = sys.prefix
    venv_name = os.path.basename(venv_path)
    versoes["Virtual Environment"] = venv_name

    if os.environ.get('RUN_MAIN') == 'true':
        versoes["Execution Context"] = "Django Development Server (manage.py runserver)"
    elif os.environ.get('mod_wsgi.process_group'):
        versoes["Execution Context"] = "Apache with mod_wsgi"
    

    context = {
        "titulo": { "pt": "Versões do Sistema", "en": "System Versions" },
        "versoes": versoes,
        "pacotes": pacotes,
    }
    return render(request, "administracao/versoes_sistema.html", context)

@login_required
@permission_required("users.altera_professor", raise_exception=True)
def cancela_tarefa(request, task_id):
    if request.method == "POST":
        celery_app.control.revoke(task_id, terminate=True)
    return redirect("/administracao/tarefas_agendadas")


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def conexoes_estabelecidas(request):
    """Mostra usuários conectados."""
    usuario_sem_acesso(request, (4,))  # Soh Adm
    
    mensagem = ""
    sessions = Session.objects.filter(expire_date__gte=timezone.now())
    usuarios = []
    for session in sessions:
        data = session.get_decoded()
        user_id = data.get("_auth_user_id", None)
        if user_id:
            try:
                user = PFEUser.objects.get(id=user_id)
                usuario = {
                    "usuario": user,
                    "autenticado": user.is_authenticated,
                    "desde": user.last_login,
                    "expire_date": session.expire_date,
                    "permissoes": str(user.get_all_permissions()),
                }
                usuarios.append(usuario)
            except PFEUser.DoesNotExist:
                mensagem += f"User ID {user_id} não identificado.<br>\n"
            except Exception as e:
                mensagem += f"Erro ao processar User ID {user_id}: {str(e)}<br>\n"
        else:
            mensagem += "Sessão sem User ID.<br>\n"

    context = {
        "titulo": {"pt": "Conexões Estabelecidas", "en": "Established Connections"},
        "mensagem_aviso": {"pt": mensagem, "en": mensagem},
        "usuarios": usuarios,
    }

    return render(request, "administracao/conexoes_estabelecidas.html", context=context)


@login_required
@permission_required("users.altera_professor", raise_exception=True)
def bloqueados(request):
    """Mostra usuários e ips bloqueados."""
    if request.user.tipo_de_usuario != 4:
        return HttpResponse("Você não tem privilégios")

    mes_atras = timezone.now() - datetime.timedelta(days=30)
    
    context = {
        "titulo": { "pt": "Usuários e IPs", "en": "Users and IPs" },
        "access_logs": AccessLog.objects.all().filter(attempt_time__gte=mes_atras),
        "access_attempts": AccessAttempt.objects.all(),
    }
    return render(request, "administracao/bloqueados.html", context=context)


@login_required
@permission_required("users.view_administrador", raise_exception=True)
def executa_backup(request):
    """Executa backup do sistema."""

    backup_task.delay()  # dispara a task Celery de backup do banco de dados de forma assíncrona
    mediabackup_task.delay()  # dispara a task Celery de backup de mídia de forma assíncrona
    
    context = {
        "voltar": True,
        "area_principal": True,
        "mensagem": {
            "pt": "Backup iniciado em background (mídia).",
            "en": "Media backup started in background.",
        },
    }   

    return render(request, "generic_ml.html", context=context)
