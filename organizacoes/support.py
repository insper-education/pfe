#!/usr/bin/env python
"""
Desenvolvido para o Projeto Final de Engenharia.

Autor: Luciano Pereira Soares <lpsoares@insper.edu.br>
Data: 1 de Dezembro de 2023
"""

import datetime
import dateutil.parser
import json
import logging
import time

from collections import OrderedDict

from PyPDF2 import PdfFileReader

from django.shortcuts import get_object_or_404

from django.conf import settings

from projetos.models import Projeto, Organizacao, Documento, Configuracao
from projetos.support import get_upload_path, simple_upload

from documentos.models import TipoDocumento


logger = logging.getLogger("django")


def _getFields(obj, tree=None, retval=None, fileobj=None):
    """
    Extracts field data if this PDF contains interactive form fields.

    The *tree* and *retval* parameters are for recursive use.

    :param fileobj: A file object (usually a text file) to write
        a report to on all interactive form fields found.
    :return: A dictionary where each key is a field name, and each
        value is a :class:`Field<PyPDF2.generic.Field>` object. By
        default, the mapping name is used for keys.
    :rtype: dict, or ``None`` if form data could not be located.
    """
    fieldAttributes = {'/FT': 'Field Type', '/Parent': 'Parent', '/T': 'Field Name', '/TU': 'Alternate Field Name',
                       '/TM': 'Mapping Name', '/Ff': 'Field Flags', '/V': 'Value', '/DV': 'Default Value'}
    if retval is None:
        retval = OrderedDict()
        catalog = obj.trailer["/Root"]
        # get the AcroForm tree
        if "/AcroForm" in catalog:
            tree = catalog["/AcroForm"]
        else:
            return None
    if tree is None:
        return retval

    obj._checkKids(tree, retval, fileobj)
    for attr in fieldAttributes:
        if attr in tree:
            # Tree is a field
            obj._buildField(tree, retval, fileobj, fieldAttributes)
            break

    if "/Fields" in tree:
        fields = tree["/Fields"]
        for f in fields:
            field = f.getObject()
            obj._buildField(field, retval, fileobj, fieldAttributes)

    return retval


# Para pegar os campos do PDF
def get_form_fields(infile):
    try:
        infile = PdfFileReader(open(infile, "rb"))
        fields = _getFields(infile)
        return fields
    except Exception as e:
        raise ValueError(f"Erro ao ler o arquivo PDF: {str(e)}")

# Adiciona um novo documento na base de dados
def cria_documento(request, forca_confidencial=False, usuario=None):
    projeto = None
    projeto_id = request.POST.get("projeto", "")
    if projeto_id:
        projeto = Projeto.objects.get(id=projeto_id)

    data = datetime.datetime.now()
    if "data" in request.POST:
        try:
            data = dateutil.parser\
                .parse(request.POST["data"])
        except (ValueError, OverflowError):
            pass

    tipo_documento = 38   # Outros
    try:
        tipo_documento = int(request.POST.get("tipo_documento", 38))
    except (ValueError, OverflowError):
        pass

    tipo = get_object_or_404(TipoDocumento, id=tipo_documento)
    if request.user.tipo_de_usuario not in json.loads(tipo.gravar):  # Verifica se usuário tem privilégios para gravar tipo de arquivo
        return "<h1>Sem privilégios para gravar tipo de arquivo!</h1>"

    link = request.POST.get("link", None)
    if not (link and link.strip()):
        link = None
    if link:
        if link[:4] != "http":
            link = "http://" + link

        max_length = Documento._meta.get_field("link").max_length
        if len(link) > max_length - 1:
            return "<h1>Erro: Nome do link maior que " + str(max_length) + " caracteres.</h1>"

    content_length_header = request.META.get("CONTENT_LENGTH")
    content_type = request.META.get("CONTENT_TYPE", "")
    leitura_upload_inicio = time.time()

    # Validação extra: verificar tamanho do content_length ANTES de processar
    if content_length_header:
        try:
            content_length = int(content_length_header)
            configuracao = Configuracao.objects.only("maxMB_filesize").first()
            if configuracao and request.user.tipo_de_usuario != 4:
                max_size_bytes = configuracao.maxMB_filesize * 1048576
                if content_length > max_size_bytes:
                    logger.warning(
                        "Upload FILES rejected - size exceeds limit | user_id=%s | path=%s | content_length=%s | max_size_bytes=%s",
                        getattr(request.user, "id", None),
                        request.path,
                        content_length,
                        max_size_bytes,
                    )
                    return f"<h1>Erro: Tamanho do arquivo maior que o permitido de {configuracao.maxMB_filesize}MB.</h1>"
        except (ValueError, TypeError):
            pass

    logger.warning(
        "Upload FILES read started | user_id=%s | path=%s | content_length=%s | content_type=%s",
        getattr(request.user, "id", None),
        request.path,
        content_length_header,
        content_type,
    )

    try:
        arquivo_upload = request.FILES.get("arquivo")
    except Exception:
        logger.exception(
            "Upload FILES read failed | user_id=%s | path=%s | content_length=%s | duration=%.2f seconds",
            getattr(request.user, "id", None),
            request.path,
            content_length_header,
            time.time() - leitura_upload_inicio,
        )
        raise

    logger.warning(
        "Upload FILES read finished | user_id=%s | path=%s | has_file=%s | filename=%s | file_size=%s | duration=%.2f seconds",
        getattr(request.user, "id", None),
        request.path,
        bool(arquivo_upload),
        getattr(arquivo_upload, "name", None),
        getattr(arquivo_upload, "size", None),
        time.time() - leitura_upload_inicio,
    )

    max_length = Documento._meta.get_field("documento").max_length
    if arquivo_upload and len(arquivo_upload.name) > max_length - 1:
            return "<h1>Erro: Nome do arquivo maior que " + str(max_length) + " caracteres.</h1>"

    configuracao = Configuracao.objects.only("maxMB_filesize").first()
    if arquivo_upload and configuracao and request.user.tipo_de_usuario != 4:
        max_size_bytes = configuracao.maxMB_filesize * 1048576
        if arquivo_upload.size > max_size_bytes:
            return "<h1>Erro: Tamanho do arquivo maior que o permitido de " + str(configuracao.maxMB_filesize) + "MB.</h1>"

    # (0, 'Português'),
    # (1, 'Inglês'),
    lingua_do_documento = 0 # Valor default
    lingua = request.POST.get("lingua_do_documento", "portugues")
    if lingua == "ingles":
        lingua_do_documento = 1
    
    anotacao = request.POST.get("anotacao", None)
    if not (anotacao and anotacao.strip()):
        anotacao = None
    if anotacao:
        max_length = Documento._meta.get_field("anotacao").max_length
        if len(anotacao) > max_length - 1:
            return "<h1>Erro: Anotação maior que " + str(max_length) + " caracteres.</h1>"

    if forca_confidencial:
        confidencial = True
    else:
        confidencial = "confidencial" in request.POST and request.POST["confidencial"] == "true"

    if "documentos" in request.POST and len(request.POST["documentos"])>0:
        # Buscando documento na base de dados
        documento = get_object_or_404(Documento, id=request.POST["documentos"])
    else:
        documento = Documento()  # Criando documento na base de dados

    if "organizacao" in request.POST and request.POST["organizacao"] != "":
        documento.organizacao = get_object_or_404(Organizacao, id=request.POST["organizacao"])

    documento.projeto = projeto
    documento.tipo_documento = tipo
    documento.data = data
    documento.link = link
    documento.anotacao = anotacao
    documento.lingua_do_documento = lingua_do_documento
    documento.confidencial = confidencial

    # Rotina para permitir que o documento seja tolerado mesmo que entregue atrasado
    if request.user.eh_admin:
        if "atraso_tolerado" in request.POST and request.POST["atraso_tolerado"] == "true":
            documento.atraso_tolerado = True
        else:
            documento.atraso_tolerado = False

    if usuario is not None:
        documento.usuario = usuario
    else:
        documento.usuario = request.user

    algum_arquivo = False
    if arquivo_upload:
        arquivo = simple_upload(arquivo_upload,
                                path=get_upload_path(documento, ''),
                                valida="documento")
        if arquivo is None:
            return "<h1>Erro: Tipo de arquivo não permitido para este upload.</h1>"
        documento.documento = arquivo[len(settings.MEDIA_URL):]
        algum_arquivo = True

    if "documentos" in request.POST:
        algum_arquivo = True

    if (not algum_arquivo) and (link is None):
        return "<h1>Erro: Arquivo ou link não informado corretamente.</h1>"

    documento.save()

    return None
