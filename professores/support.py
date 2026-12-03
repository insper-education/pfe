#!/usr/bin/env python
"""
Desenvolvido para o Projeto Final de Engenharia.

Autor: Luciano Pereira Soares <lpsoares@insper.edu.br>
Data: 17 de Dezembro de 2020
"""

import datetime
import dateutil.parser
import logging

from urllib.parse import urlparse

from google.oauth2.credentials import Credentials
from google.auth.transport.requests import AuthorizedSession, Request
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
import uuid as _uuid

from django.conf import settings
from django.db.models import Q
from django.db.models.functions import Lower
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone

from administracao.models import TipoEvento

from .support2 import coleta_resumo_notas_bancas

from academica.models import Exame, Composicao
from academica.support import filtra_entregas
from academica.support5 import filtra_composicoes

#from documentos.models import TipoDocumento

from estudantes.models import Pares

from projetos.messages import email, render_message
from projetos.models import Organizacao, Projeto, Banca, Encontro
#from projetos.models import ObjetivosDeAprendizagem
from projetos.models import Avaliacao2, Observacao
from projetos.models import Avaliacao_Velha, Observacao_Velha
from projetos.models import Configuracao, Documento, Evento
from projetos.support2 import busca_relatos

from users.models import PFEUser, Professor, Aluno, Alocacao
from users.support import adianta_semestre, ordena_nomes


logger = logging.getLogger("django")  # Para marcar mensagens de log

GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/meetings.space.settings",
]


def _calendar_timezone_name():
    return getattr(settings, "TIME_ZONE", None) or "America/Sao_Paulo"


def _google_calendar_service():
    if not all([
        getattr(settings, "GOOGLE_CLIENT_ID", None),
        getattr(settings, "GOOGLE_CLIENT_SECRET", None),
        getattr(settings, "GOOGLE_REFRESH_TOKEN", None),
        getattr(settings, "GOOGLE_CALENDAR_ID", None),
    ]):
        logger.error("Credenciais do Google Calendar/Meet não configuradas.")
        return None, None

    creds = Credentials(
        token=None,
        refresh_token=settings.GOOGLE_REFRESH_TOKEN,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=settings.GOOGLE_CLIENT_ID,
        client_secret=settings.GOOGLE_CLIENT_SECRET,
        scopes=GOOGLE_SCOPES,
    )
    creds.refresh(Request())

    calendar_service = build(
        "calendar",
        "v3",
        credentials=creds,
        cache_discovery=False,
    )

    return calendar_service, creds

def configurar_meet_como_aberto(creds, join_url):
    """Configura um Google Meet para permitir entrada sem aprovação."""
    meeting_code = urlparse(join_url).path.strip("/")
    if not meeting_code:
        raise ValueError(f"Link do Google Meet inválido: {join_url}")

    # O GET aceita o código amigável (abc-defg-hij) e devolve o nome
    # canônico do espaço, que é necessário para realizar o PATCH.
    with AuthorizedSession(creds) as session:
        response = session.get(
            f"https://meet.googleapis.com/v2/spaces/{meeting_code}",
            timeout=30,
        )
        response.raise_for_status()
        space = response.json()

        response = session.patch(
            f"https://meet.googleapis.com/v2/{space['name']}",
            params={"updateMask": "config.accessType"},
            json={
                "config": {
                    "accessType": "OPEN",
                },
            },
            timeout=30,
        )
        response.raise_for_status()
        updated_space = response.json()

    access_type = updated_space.get("config", {}).get("accessType")
    if access_type != "OPEN":
        raise RuntimeError(
            f"O Google Meet não confirmou acesso OPEN: {access_type}"
        )

    logger.info(
        "Google Meet %s configurado com acesso OPEN.",
        join_url,
    )

    return updated_space


def criar_reuniao_meet(subject, start_dt, end_dt, description="", recipient_list=None, event_id=None):
    """Cria evento no Google Calendar com Meet e retorna (join_url, event_id). Retorna (None, None) se falhar."""

    try:
        recipient_list = recipient_list or []

        calendar_service, creds = _google_calendar_service()
        if not calendar_service or not creds:
            return None, None

        primary_calendar = calendar_service.calendars().get(
            calendarId="primary",
        ).execute()

        logger.info(
            "Calendário Google autenticado: id=%s, resumo=%s",
            primary_calendar.get("id"),
            primary_calendar.get("summary"),
        )

        tz_name = _calendar_timezone_name()

        event = {
            "summary": subject,
            "description": description,
            "start": {"dateTime": start_dt.isoformat(), "timeZone": tz_name},
            "end":   {"dateTime": end_dt.isoformat(),   "timeZone": tz_name},
            "attendees": [{"email": email} for email in set(recipient_list) if email],   # acaba enviando convite mas sem maiores informações
            "conferenceData": {
                "createRequest": {
                    "requestId": str(_uuid.uuid4()),
                    "conferenceSolutionKey": {"type": "hangoutsMeet"},
                }
            },
        }
        created = None
        if event_id:
            try:
                created = calendar_service.events().get(
                    calendarId=settings.GOOGLE_CALENDAR_ID, eventId=event_id,
                ).execute()
            except HttpError as exc:
                if not getattr(exc, "resp", None) or exc.resp.status != 404:
                    raise
            if created:
                conferencia = created.get("conferenceData") or {}
                status = (conferencia.get("createRequest") or {}).get("status", {}).get("statusCode")
                if not conferencia.get("entryPoints") and status != "pending":
                    created = calendar_service.events().patch(
                        calendarId=settings.GOOGLE_CALENDAR_ID, eventId=event_id,
                        body={"conferenceData": event["conferenceData"]},
                        conferenceDataVersion=1, sendUpdates="none",
                    ).execute()
            else:
                event["id"] = event_id
        if created is None:
            created = calendar_service.events().insert(
                calendarId=settings.GOOGLE_CALENDAR_ID,
                body=event,
                conferenceDataVersion=1,
                sendUpdates="none",
            ).execute()

        logger.info(
            "Evento Google criado: id=%s, organizer=%s, htmlLink=%s",
            created.get("id"),
            created.get("organizer", {}).get("email"),
            created.get("htmlLink"),
        )

        entry_points = (created.get("conferenceData") or {}).get("entryPoints") or []
        join_url = next((ep["uri"] for ep in entry_points if ep.get("entryPointType") == "video"), None)

        if not join_url:
            logger.error(
                "Evento %s foi criado, mas o Google não retornou o link do Meet.",
                created.get("id"),
            )
            return None, created.get("id")

        try:
            configurar_meet_como_aberto(creds, join_url)
        except Exception:
            # O evento já existe. Não retornamos None para evitar que uma nova
            # tentativa crie outro evento duplicado.
            logger.exception(
                "Meet criado, mas não foi possível configurar acesso OPEN: %s",
                join_url,
            )

        return join_url, created.get("id")
    except Exception as exc:
        logger.error("Erro ao criar reunião Google Meet: %s", exc)
        return None, None


def gerar_meet_encontro(encontro, subject=None, recipient_list=None):
    """Gera ou recupera o Meet do encontro e salva o link."""
    if encontro.link:
        return True
    if not encontro.startDate:
        logger.error("Mentoria sem data para gerar Meet: encontro_id=%s", encontro.id)
        return False
    end_dt = encontro.endDate or (encontro.startDate + datetime.timedelta(hours=1))
    if subject is None:
        tema = encontro.tematica.nome if encontro.tematica else "Encontro"
        subject = f"Capstone | Mentoria - {tema} - Agendada"
        if encontro.projeto and encontro.projeto.organizacao:
            subject += " [" + encontro.projeto.organizacao.nome + "] " + encontro.projeto.get_titulo()
    if recipient_list is None:
        recipient_list = []
        if encontro.facilitador and encontro.facilitador.email:
            recipient_list.append(encontro.facilitador.email)
        if encontro.projeto:
            recipient_list.extend(
                alocacao.aluno.user.email for alocacao in encontro.projeto.alocacao_set.all()
            )
    event_id = _uuid.uuid5(_uuid.NAMESPACE_DNS, f"pfe-encontro-{encontro.id}").hex
    join_url, _ = criar_reuniao_meet(
        subject, encontro.startDate, end_dt,
        recipient_list=recipient_list, event_id=event_id,
    )
    if not join_url:
        return False
    encontro.link = join_url
    encontro.save(update_fields=["link"])
    return True


def _google_banca_event_id(banca):
    # Event ID do Google deve usar caracteres compatíveis com base32hex.
    return _uuid.uuid5(_uuid.NAMESPACE_DNS, f"pfe-banca-{banca.id}").hex


def _sync_banca_google_calendar(banca, subject, recipient_list, excluida=False, organizer_email=None, organizer_name=None,
                                gerar_meet=False):
    if not banca or not banca.id:
        return None

    event_id = _google_banca_event_id(banca)

    try:
        calendar_service, creds = _google_calendar_service()
        if not calendar_service:
            return None

        if excluida:
            try:
                calendar_service.events().patch(
                    calendarId=settings.GOOGLE_CALENDAR_ID,
                    eventId=event_id,
                    body={"status": "cancelled"},
                    sendUpdates="none",
                ).execute()
                logger.info("Evento de banca cancelado no Google Calendar: banca_id=%s, event_id=%s", banca.id, event_id)
                return event_id
            except HttpError as exc:
                if getattr(exc, "resp", None) and exc.resp.status == 404:
                    logger.info("Evento de banca não encontrado para cancelamento: banca_id=%s, event_id=%s", banca.id, event_id)
                    return None
                raise

        if not banca.startDate:
            logger.error("Banca sem data de início, não foi possível sincronizar no Google Calendar: banca_id=%s", banca.id)
            return None

        end_dt = banca.endDate or (banca.startDate + datetime.timedelta(hours=1))
        projeto = banca.get_projeto()
        tz_name = _calendar_timezone_name()
        if projeto:
            link_projeto = settings.SERVER + reverse("projeto_infos", args=[projeto.id])
        else:
            link_projeto = None

        location_parts = []
        if banca.location:
            location_parts.append(banca.location)
        if banca.link:
            location_parts.append(banca.link)
        location = " | ".join(location_parts) if location_parts else "A definir"

        orientador_texto = organizer_name or "A definir"
        if not organizer_name and (projeto and projeto.orientador and projeto.orientador.user):
            orientador_texto = projeto.orientador.user.get_full_name()

        if projeto:
            descricao_linhas = [
                f"Banca do Projeto {projeto.get_titulo_org()}",
                "",
                f"Responsável (orientador): {orientador_texto}",
                f"Projeto: {projeto.get_titulo_org()}",
                f"Link do projeto: {link_projeto}",
            ]
        else:
            descricao_linhas = [
                f"Banca",
            ]
        if banca.link:
            descricao_linhas.insert(2, f"Link: {banca.link}")

        attendees = []
        seen_emails = set()
        for email_dest in recipient_list:
            if not email_dest or email_dest in seen_emails:
                continue
            seen_emails.add(email_dest)
            attendees.append({"email": email_dest})

        if organizer_email and organizer_email not in seen_emails:
            attendees.append({"email": organizer_email})

        event_payload = {
            "summary": subject,
            "description": "\n".join(descricao_linhas),
            "start": {"dateTime": banca.startDate.isoformat(), "timeZone": tz_name},
            "end": {"dateTime": end_dt.isoformat(), "timeZone": tz_name},
            "location": location,
            "attendees": attendees,
        }
        if link_projeto:
            event_payload["source"] = {"title": "Capstone PFE", "url": link_projeto}

        try:
            existente = calendar_service.events().get(
                calendarId=settings.GOOGLE_CALENDAR_ID, eventId=event_id,
            ).execute()
        except HttpError as exc:
            if getattr(exc, "resp", None) and exc.resp.status == 404:
                existente = {}
            else:
                raise
        conferencia = existente.get("conferenceData") or {}
        entry_points = conferencia.get("entryPoints") or []
        join_url = next((ep.get("uri") for ep in entry_points if ep.get("entryPointType") == "video"), None)
        if gerar_meet:
            status = (conferencia.get("createRequest") or {}).get("status", {}).get("statusCode")
            if not join_url and status != "pending":
                event_payload["conferenceData"] = {
                    "createRequest": {
                        "requestId": str(_uuid.uuid4()),
                        "conferenceSolutionKey": {"type": "hangoutsMeet"},
                    }
                }
        elif join_url and join_url != banca.link:
            event_payload["conferenceData"] = None

        try:
            evento = calendar_service.events().patch(
                calendarId=settings.GOOGLE_CALENDAR_ID,
                eventId=event_id,
                body=event_payload,
                sendUpdates="none",
                conferenceDataVersion=1,
            ).execute()
            logger.info("Evento de banca atualizado no Google Calendar: banca_id=%s, event_id=%s", banca.id, event_id)
        except HttpError as exc:
            if getattr(exc, "resp", None) and exc.resp.status == 404:
                event_payload["id"] = event_id
                evento = calendar_service.events().insert(
                    calendarId=settings.GOOGLE_CALENDAR_ID,
                    body=event_payload,
                    sendUpdates="none",
                    conferenceDataVersion=1,
                ).execute()
                logger.info("Evento de banca criado no Google Calendar: banca_id=%s, event_id=%s", banca.id, event_id)
            else:
                raise

        if gerar_meet:
            entry_points = (evento.get("conferenceData") or {}).get("entryPoints") or []
            join_url = next((ep.get("uri") for ep in entry_points if ep.get("entryPointType") == "video"), None) or join_url
            if not join_url:
                logger.error("Google não retornou o link do Meet para a banca %s.", banca.id)
                return None
            try:
                configurar_meet_como_aberto(creds, join_url)
            except Exception:
                logger.exception("Meet criado, mas não foi possível configurar acesso OPEN: %s", join_url)
            return join_url
        return event_id
    except Exception:
        logger.exception("Falha ao sincronizar banca no Google Calendar: banca_id=%s", banca.id)
        return None


def _ics_escape(text):
    if text is None:
        return ""
    return str(text).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _ics_format_dt(dt):
    if dt is None:
        return None

    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_default_timezone())
    dt_utc = dt.astimezone(datetime.timezone.utc)
    return dt_utc.strftime("%Y%m%dT%H%M%SZ")


def _ics_format_local_dt(dt):
    if dt is None:
        return None

    # Para DTSTART/DTEND, preserva horário local de São Paulo no ICS
    # para evitar deslocamentos de 1h em clientes como Outlook.
    if timezone.is_naive(dt):
        dt_local = dt
    else:
        dt_local = timezone.localtime(dt, timezone.get_default_timezone()).replace(tzinfo=None)

    return dt_local.strftime("%Y%m%dT%H%M%S")


def _calendar_invite_banca(banca, subject, recipient_list, mensagem, atualizada=False, excluida=False,
                           organizer_email=None, organizer_name=None):
    projeto = banca.get_projeto()
    tz_name = _calendar_timezone_name()

    domain = settings.EMAIL_HOST_USER.split("@")[-1] if "@" in settings.EMAIL_HOST_USER else "localhost"
    uid = banca.calendar_uid or f"banca-{banca.id}@{domain}"
    method = "CANCEL" if excluida else "REQUEST"
    status = "CANCELLED" if excluida else "CONFIRMED"
    organizer_mail = organizer_email or settings.EMAIL_HOST_USER
    organizer_cn = organizer_name or "Capstone"

    start_dt = _ics_format_local_dt(banca.startDate)
    end_reference = banca.endDate
    if not end_reference and banca.startDate:
        end_reference = banca.startDate + datetime.timedelta(hours=1)
    end_dt = _ics_format_local_dt(end_reference)

    if not start_dt or not end_dt:
        return None

    sequence_base = banca.calendar_sequence or 0
    sequence = sequence_base + 1 if (atualizada or excluida) else sequence_base

    if projeto:
        link_projeto = settings.SERVER + reverse("projeto_infos", args=[projeto.id])
    else:
        link_projeto = None 

    estudantes = []
    if banca.alocacao:
        estudantes = [banca.alocacao.aluno]
    elif projeto:
        estudantes = list(Aluno.objects.filter(alocacao__projeto=projeto).filter(trancado=False).distinct())
    else:
        estudantes = []

    
    if projeto:
        descricao_linhas = [f"Banca do Projeto {projeto.get_titulo_org()}"]
    else:
        descricao_linhas = [f"Banca"]

    if banca.link:
        descricao_linhas.append("")
        descricao_linhas.append(f"Link: {banca.link}")
    if projeto and projeto.orientador and projeto.orientador.user:
        descricao_linhas.append("")
        descricao_linhas.append(f"Orientador: {projeto.orientador.user.get_full_name()}")

    membros = banca.membros()
    if membros:
        descricao_linhas.append("")
        descricao_linhas.append("Membros da banca:")
        for membro in membros:
            membro_linha = f"- {membro.get_full_name()}"
            if projeto and projeto.orientador and membro == projeto.orientador.user:
                membro_linha += " [orientador]"
            descricao_linhas.append(membro_linha)

    if estudantes:
        descricao_linhas.append("")
        descricao_linhas.append("Estudantes:")
        for estudante in estudantes:
            descricao_linhas.append(f"- {estudante.user.get_full_name()}")

    if projeto:
        descricao_linhas.append("")
        descricao_linhas.append(f"Projeto: {projeto.get_titulo_org()}")
        descricao_linhas.append(f"Link do projeto: {link_projeto}")
    descricao = "\n".join(descricao_linhas)

    attendees_by_email = {}
    for membro in membros:
        if membro and membro.email:
            attendees_by_email[membro.email] = membro.get_full_name()

    for estudante in estudantes:
        if estudante and estudante.user and estudante.user.email:
            attendees_by_email[estudante.user.email] = estudante.user.get_full_name()

    for email_dest in recipient_list:
        if email_dest and email_dest not in attendees_by_email:
            attendees_by_email[email_dest] = email_dest

    attendees = []
    for email_dest, nome in sorted(attendees_by_email.items(), key=lambda item: item[0]):
        attendees.append(
            f"ATTENDEE;CN={_ics_escape(nome)};ROLE=REQ-PARTICIPANT;RSVP=FALSE:mailto:{email_dest}"
        )

    location_parts = []
    if banca.location:
        location_parts.append(banca.location)
    if banca.link:
        location_parts.append(banca.link)
    location = " | ".join(location_parts) if location_parts else "A definir"

    lines = [
        "BEGIN:VCALENDAR",
        "PRODID:-//Insper//Capstone PFE//PT-BR",
        "VERSION:2.0",
        "CALSCALE:GREGORIAN",
        f"METHOD:{method}",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"SEQUENCE:{sequence}",
        f"DTSTAMP:{_ics_format_dt(timezone.now())}",
        f"DTSTART;TZID={tz_name}:{start_dt}",
        f"DTEND;TZID={tz_name}:{end_dt}",
        f"SUMMARY:{_ics_escape(subject)}",
        f"DESCRIPTION:{_ics_escape(descricao)}",
        f"LOCATION:{_ics_escape(location)}",
        f"STATUS:{status}",
        f"URL:{_ics_escape(link_projeto)}",
        f"ORGANIZER;CN={_ics_escape(organizer_cn)}:mailto:{organizer_mail}",
        "X-MICROSOFT-ISRESPONSEREQUESTED:FALSE",
        *attendees,
        "END:VEVENT",
        "END:VCALENDAR",
    ]

    return {
        "filename": f"banca_{banca.id}.ics",
        "method": method,
        "uid": uid,
        "sequence": sequence,
        "content": "\r\n".join(lines) + "\r\n",
    }


def _calendar_invite_encontro(encontro, subject, recipient_list, atualizada=False, excluida=False,
                           organizer_email=None, organizer_name=None):
    projeto = encontro.get_projeto()
    tz_name = _calendar_timezone_name()

    domain = settings.EMAIL_HOST_USER.split("@")[-1] if "@" in settings.EMAIL_HOST_USER else "localhost"
    uid = encontro.calendar_uid or f"encontro-{encontro.id}@{domain}"
    method = "CANCEL" if excluida else "REQUEST"
    status = "CANCELLED" if excluida else "CONFIRMED"
    organizer_mail = organizer_email or settings.EMAIL_HOST_USER
    organizer_cn = organizer_name or "Capstone"

    start_dt = _ics_format_local_dt(encontro.startDate)
    end_reference = encontro.endDate
    if not end_reference and encontro.startDate:
        end_reference = encontro.startDate + datetime.timedelta(hours=1)
    end_dt = _ics_format_local_dt(end_reference)

    if not start_dt or not end_dt:
        return None

    sequence_base = encontro.calendar_sequence or 0
    sequence = sequence_base + 1 if (atualizada or excluida) else sequence_base

    if projeto:
        link_projeto = settings.SERVER + reverse("projeto_infos", args=[projeto.id])
    else:
        link_projeto = None

    estudantes = []
    if encontro.alocacao:
        estudantes = [encontro.alocacao.aluno]
    else:
        estudantes = list(Aluno.objects.filter(alocacao__projeto=projeto).filter(trancado=False).distinct())

    if projeto:
        descricao_linhas = [f"Mentoria de Projeto {projeto.get_titulo_org()}"]
    else:
        descricao_linhas = [f"Mentoria de Projeto"]
    
    if encontro.link:
        descricao_linhas.append("")
        descricao_linhas.append(f"Link: {encontro.link}")

    descricao_linhas.append(f"Facilitador: {encontro.facilitador.get_full_name() if encontro.facilitador else 'A definir'}")

    if estudantes:
        descricao_linhas.append("")
        descricao_linhas.append("Estudantes:")
        for estudante in estudantes:
            descricao_linhas.append(f"- {estudante.user.get_full_name()}")

    descricao_linhas.append("")

    descricao = "\n".join(descricao_linhas)

    attendees_by_email = {}

    if encontro.facilitador and encontro.facilitador.email:
        attendees_by_email[encontro.facilitador.email] = encontro.facilitador.get_full_name()

    for estudante in estudantes:
        if estudante and estudante.user and estudante.user.email:
            attendees_by_email[estudante.user.email] = estudante.user.get_full_name()

    for email_dest in recipient_list:
        if email_dest and email_dest not in attendees_by_email:
            attendees_by_email[email_dest] = email_dest

    attendees = []
    for email_dest, nome in sorted(attendees_by_email.items(), key=lambda item: item[0]):
        attendees.append(
            f"ATTENDEE;CN={_ics_escape(nome)};ROLE=REQ-PARTICIPANT;RSVP=FALSE:mailto:{email_dest}"
        )

    location_parts = []
    if encontro.link:
        location_parts.append(encontro.link)
    location = " | ".join(location_parts) if location_parts else ""

    lines = [
        "BEGIN:VCALENDAR",
        "PRODID:-//Insper//Capstone PFE//PT-BR",
        "VERSION:2.0",
        "CALSCALE:GREGORIAN",
        f"METHOD:{method}",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"SEQUENCE:{sequence}",
        f"DTSTAMP:{_ics_format_dt(timezone.now())}",
        f"DTSTART;TZID={tz_name}:{start_dt}",
        f"DTEND;TZID={tz_name}:{end_dt}",
        f"SUMMARY:{_ics_escape(subject)}",
        f"DESCRIPTION:{_ics_escape(descricao)}",
        f"LOCATION:{_ics_escape(location)}",
        f"STATUS:{status}",
        f"URL:{_ics_escape(link_projeto)}",
        f"ORGANIZER;CN={_ics_escape(organizer_cn)}:mailto:{organizer_mail}",
        "X-MICROSOFT-ISRESPONSEREQUESTED:FALSE",
        *attendees,
        "END:VEVENT",
        "END:VCALENDAR",
    ]

    return {
        "filename": f"encontro_{encontro.id}.ics",
        "method": method,
        "uid": uid,
        "sequence": sequence,
        "content": "\r\n".join(lines) + "\r\n",
    }


def _calendar_invite_reuniao(reuniao, subject, recipient_list, mensagem, atualizada=False, excluida=False,
                           organizer_email=None, organizer_name=None):
    projeto = reuniao.get_projeto()
    tz_name = _calendar_timezone_name()

    domain = settings.EMAIL_HOST_USER.split("@")[-1] if "@" in settings.EMAIL_HOST_USER else "localhost"
    uid = reuniao.calendar_uid or f"reuniao-{reuniao.id}@{domain}"
    method = "CANCEL" if excluida else "REQUEST"
    status = "CANCELLED" if excluida else "CONFIRMED"
    organizer_mail = organizer_email or settings.EMAIL_HOST_USER
    organizer_cn = organizer_name or "Capstone"

    start_dt = _ics_format_local_dt(reuniao.data_hora)
    end_reference = reuniao.data_hora + datetime.timedelta(hours=1) if reuniao.data_hora else None
    end_dt = _ics_format_local_dt(end_reference)

    if not start_dt or not end_dt:
        return None

    sequence_base = reuniao.calendar_sequence or 0
    sequence = sequence_base + 1 if (atualizada or excluida) else sequence_base

    if projeto:
        link_projeto = settings.SERVER + reverse("projeto_infos", args=[projeto.id])
    else:
        link_projeto = None

    if projeto:
        descricao_linhas = [f"Reunião de Projeto {projeto.get_titulo_org()}"]
    else:
        descricao_linhas = [f"Reunião de Projeto"]

    if reuniao.local:
        descricao_linhas.append("")
        descricao_linhas.append(f"Local: {reuniao.local}")

    if projeto and projeto.orientador and projeto.orientador.user:
        descricao_linhas.append("")
        descricao_linhas.append(f"Orientador: {projeto.orientador.user.get_full_name()}")

    descricao_linhas.append("")

    if projeto:
        descricao_linhas.append(f"Projeto: {projeto.get_titulo_org()}")
        descricao_linhas.append(f"Link do projeto: {link_projeto}")

    descricao = "\n".join(descricao_linhas)

    attendees_by_email = {}

    for email_dest in recipient_list:
        if email_dest and email_dest not in attendees_by_email:
            attendees_by_email[email_dest] = email_dest

    attendees = []
    for email_dest, nome in sorted(attendees_by_email.items(), key=lambda item: item[0]):
        attendees.append(
            f"ATTENDEE;CN={_ics_escape(nome)};ROLE=REQ-PARTICIPANT;RSVP=FALSE:mailto:{email_dest}"
        )

    location_parts = []
    if reuniao.local:
        location_parts.append(reuniao.local)
    location = " | ".join(location_parts) if location_parts else ""

    lines = [
        "BEGIN:VCALENDAR",
        "PRODID:-//Insper//Capstone PFE//PT-BR",
        "VERSION:2.0",
        "CALSCALE:GREGORIAN",
        f"METHOD:{method}",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"SEQUENCE:{sequence}",
        f"DTSTAMP:{_ics_format_dt(timezone.now())}",
        f"DTSTART;TZID={tz_name}:{start_dt}",
        f"DTEND;TZID={tz_name}:{end_dt}",
        f"SUMMARY:{_ics_escape(subject)}",
        f"DESCRIPTION:{_ics_escape(descricao)}",
        f"LOCATION:{_ics_escape(location)}",
        f"STATUS:{status}",
        f"URL:{_ics_escape(link_projeto)}",
        f"ORGANIZER;CN={_ics_escape(organizer_cn)}:mailto:{organizer_mail}",
        "X-MICROSOFT-ISRESPONSEREQUESTED:FALSE",
        *attendees,
        "END:VEVENT",
        "END:VCALENDAR",
    ]

    return {
        "filename": f"reuniao_{reuniao.id}.ics",
        "method": method,
        "uid": uid,
        "sequence": sequence,
        "content": "\r\n".join(lines) + "\r\n",
    }


def calcula_interseccao_bancas(banca, startDate, endDate, limite_salas_bancas):
    """Calcula se a banca intersecta com outras bancas (e trata se for criada ou editada)."""
    
    intersecta = 0

    intersectadas = Banca.objects.filter(Q(endDate__gt=startDate) & Q(startDate__lt=endDate))
    
    if banca is not None:                
        # Pega todas as bancas que intersectam com o período informado
        intersectadas = intersectadas.exclude(id=banca.id)
    
    # Verifica entre as bancas intersectadas se elas também se intersectam
    for intersectada in intersectadas:

        b_start = intersectadas.filter(Q(endDate__gt=intersectada.startDate) & Q(startDate__lte=intersectada.startDate)).exclude(id=intersectada.id)
        b_end = intersectadas.filter(Q(endDate__gt=intersectada.endDate) & Q(startDate__lte=intersectada.endDate)).exclude(id=intersectada.id)
        if banca:
            b_start = b_start.exclude(id=banca.id)
            b_end = b_end.exclude(id=banca.id)
        c_start = b_start.count() + 1  # Pelo menos coincide com a banca sendo agendada/reagendada
        c_end = b_end.count() + 1  # Pelo menos coincide com a banca sendo agendada/reagendada
        
        intersecta = max(intersecta, c_start, c_end)

    return intersecta >= limite_salas_bancas


def editar_banca(banca, request):
    """Edita os valores de uma banca por um request Http."""

    atualizacao = []

    if "tipo" not in request.POST or request.POST["tipo"] == "":
        return "Tipo de banca não informado!", None, atualizacao

    if "gerar_meet" in request.POST and request.POST.get("link", "").strip():
        return "Para gerar um Google Meet, apague primeiro o link informado.", None, atualizacao
    
    if not request.user.eh_admin:  # Caso não Administrador
        # Verifica se a banca não intersecta com outras bancas
        if "inicio" in request.POST and "fim" in request.POST:
            startDate = dateutil.parser.parse(request.POST["inicio"])
            endDate = dateutil.parser.parse(request.POST["fim"])
            configuracao = get_object_or_404(Configuracao)
            if calcula_interseccao_bancas(banca, startDate, endDate, configuracao.limite_salas_bancas):
                return f"Mais de {configuracao.limite_salas_bancas} bancas agendadas para o mesmo horário! Agendamento não realizado.", None, atualizacao
        else:
            return "Data de início ou fim não informada!", None, atualizacao

    if banca is None:
        banca = Banca()

    try:
        tipo = get_object_or_404(TipoEvento, sigla=request.POST["tipo"])
        if banca.tipo_evento != tipo:
            atualizacao += ["Tipo de banca"]
            banca.tipo_evento = tipo
    except Http404:
        return "Tipo de evento não encontrado!", None, atualizacao
    
    if "projeto" in request.POST and request.POST["projeto"] != "":
        try:
            projeto = Projeto.objects.get(id=request.POST.get("projeto"))
            if banca.projeto != projeto:
                atualizacao += ["Projeto"]
                banca.projeto = projeto
        except Projeto.DoesNotExist:
            return "Projeto não encontrado!", None, atualizacao
    
    if "alocacao" in request.POST and request.POST["alocacao"] != "":
        try:
            alocacao = Alocacao.objects.get(id=request.POST.get("alocacao"))
            if banca.alocacao != alocacao:
                atualizacao += ["Alocação"]
                banca.alocacao = alocacao
        except Alocacao.DoesNotExist:
            return "Alocação não encontrada!", None, atualizacao
    
    try:
        startDate = dateutil.parser.parse(request.POST.get("inicio"))
        if banca.startDate != startDate:
            atualizacao += ["Data de início"]
            banca.startDate = startDate
    except (ValueError, OverflowError):
        banca.startDate = None
    try:
        endDate = dateutil.parser.parse(request.POST.get("fim"))
        if banca.endDate != endDate:
            atualizacao += ["Data de fim"]
            banca.endDate = endDate
    except (ValueError, OverflowError):
        banca.endDate = None

    try:
        location = request.POST.get("local")
        if banca.location != location:
            atualizacao += ["Local"]
            banca.location = location
        else:
            if "Data de início" in atualizacao and banca.location and banca.location != "":
                # Se a data mudou, mas o local não, informar que o local também deveria mudar
                banca.location = "DATA ATUALIZADA, VERIFICAR LOCAL (" + banca.location + ")"
        link = request.POST.get("link")
        if banca.link != link:
            atualizacao += ["Link"]
            banca.link = link
    except Exception as e:
        return f"Erro ao atualizar local ou link: {e}", None, atualizacao

    try:
        observacoes = request.POST.get("observacoes")
        if banca.observacoes != observacoes:
            atualizacao += ["Observações"]
            banca.observacoes = observacoes
    except Exception as e:
        return f"Erro ao atualizar observações: {e}", None, atualizacao

    try:
        if "membro1" in request.POST and request.POST["membro1"].isnumeric():
            membro1 = PFEUser.objects.get(id=int(request.POST["membro1"]))
            if banca.membro1 != membro1:
                atualizacao += ["1º Membro da banca"]
                banca.membro1 = membro1
        else:
            banca.membro1 = None
        if "membro2" in request.POST and request.POST["membro2"].isnumeric():
            membro2 = PFEUser.objects.get(id=int(request.POST["membro2"]))
            if banca.membro2 != membro2:
                atualizacao += ["2º Membro da banca"]
                banca.membro2 = membro2
        else:
            banca.membro2 = None
        if "membro3" in request.POST and request.POST["membro3"].isnumeric():
            membro3 = PFEUser.objects.get(id=int(request.POST["membro3"]))
            if banca.membro3 != membro3:
                atualizacao += ["3º Membro da banca"]
                banca.membro3 = membro3
        else:
            banca.membro3 = None
    except PFEUser.DoesNotExist:
        return "Membro da banca não encontrado!", None, atualizacao

    banca.save()

    return None, banca, atualizacao


def coleta_membros_banca(banca=None):
    # Se banca informada, retorna todas as pessoas para a Banca e os membros da banca
    # senão retorna todos os professores e todos os falconis
    sigla = banca.sigla if banca else None
    id_membros = []

    if (banca is None) or sigla in ["BF", "BI", "P"]:  # Banca Final, Intermediária e Probation
        academicos = PFEUser.objects.filter(tipo_de_usuario__in=[2, 4])

    if (banca is None) or sigla == "F":  # Banca Falconi
        try:
            organizacao = Organizacao.objects.get(sigla="Falconi")
            falconis = PFEUser.objects.filter(parceiro__organizacao=organizacao)
        except Organizacao.DoesNotExist:
            raise Http404("Organização Falconi não encontrada!")

    if banca:
        id_membros.extend(membro.id for membro in banca.membros())
        if sigla == "F":    
            pessoas = ordena_nomes(falconis)
            membros = ordena_nomes(falconis.filter(pk__in=id_membros))
        else:
            pessoas = ordena_nomes(academicos)
            membros = ordena_nomes(academicos.filter(pk__in=id_membros))
        return pessoas, membros
    else:
        academicos = ordena_nomes(academicos)
        falconis = ordena_nomes(falconis)
        return academicos, falconis


def recupera_orientadores_por_semestre(configuracao):
    """Recupera listas de orientadores de projetos ordenadas por semestre."""
    professores_pfe = []
    periodo = []

    ano = 2018    # Ano de início do programa
    semestre = 2  # Semestre de início do programa
    while True:
        professores = []
        grupos = []
        for professor in Professor.objects.all().order_by(Lower("user__first_name"),
                                                          Lower("user__last_name")):
            count_grupos = []
            grupos_pfe = Projeto.objects.filter(orientador=professor, ano=ano, semestre=semestre)
            if grupos_pfe:
                for grupo in grupos_pfe:  # garante que tem alunos no projeto
                    alunos_pfe = Aluno.objects.filter(alocacao__projeto=grupo)
                    if alunos_pfe:
                        count_grupos.append(grupo)
                if count_grupos:
                    professores.append(professor)
                    grupos.append(count_grupos)

        if professores:  # Se não houver nenhum orientador não cria entrada na lista
            professores_pfe.append(zip(professores, grupos))
            periodo.append(str(ano)+"."+str(semestre))

        # Para de buscar depois do semestre atual
        if ((semestre == configuracao.semestre + 1) and (ano == configuracao.ano)) or \
           (ano > configuracao.ano):
            break

        # Avança um semestre
        ano, semestre = adianta_semestre(ano, semestre)

    return zip(professores_pfe[::-1], periodo[::-1])  # inverti lista deixando os mais novos primeiro


def recupera_coorientadores_por_semestre(configuracao):
    """Recupera listas de coorientadores de projetos ordenadas por semestre."""
    professores_pfe = []
    periodo = []

    ano = 2018    # Ano de início do Capstone
    semestre = 2  # Semestre de início do Capstone

    while True:
        professores = []
        grupos = []
        for professor in Professor.objects.all().order_by(Lower("user__first_name"),
                                                          Lower("user__last_name")):
            count_grupos = []
            grupos_pfe = Projeto.objects.filter(coorientador__usuario__professor=professor, ano=ano, semestre=semestre)
            if grupos_pfe:
                for grupo in grupos_pfe:  # garante que tem alunos no projeto
                    alunos_pfe = Aluno.objects.filter(alocacao__projeto=grupo)
                    if alunos_pfe:
                        count_grupos.append(grupo)
                if count_grupos:
                    professores.append(professor)
                    grupos.append(count_grupos)
        if professores: # Se não houver nenhum co-orientador não cria entrada na lista
            professores_pfe.append(zip(professores, grupos))
            periodo.append(str(ano)+"."+str(semestre))

        # Para de buscar depois do semestre atual
        if ((semestre == configuracao.semestre + 1) and (ano == configuracao.ano)) or \
           (ano > configuracao.ano):
            break

        # Avança um semestre
        ano, semestre = adianta_semestre(ano, semestre)

    return zip(professores_pfe[::-1], periodo[::-1])  # inverti lista deixando os mais novos primeiro


def recupera_avaliadores_bancas(exame, ano, semestre):
    """Recupera listas de todos os membros das bancas especificadas."""
    pessoas = []
    bancas = []
    bancas_f = Banca.objects.filter(projeto__ano=ano, projeto__semestre=semestre, tipo_evento__sigla=exame.sigla)
    for banca in bancas_f:
        for membro in banca.membros():
            #if membro:
            pessoas.append(membro)
            bancas.append(banca)
    return zip(pessoas, bancas)


def recupera_mentorias(ano, semestre):
    """Recupera listas de todos os mentores das dinâmicas no semestre."""
    membros = []
    grupos = []

    mentores = PFEUser.objects.all()
    for mentor in mentores:

        count_encontros = []

        encontros = Encontro.objects.filter(facilitador=mentor)
        
        if int(semestre) == 2:
            encontros = encontros.filter(startDate__year=ano, startDate__month__gte=7)
        else:
            encontros = encontros.filter(startDate__year=ano, startDate__month__lte=7)
            
        if encontros:
            for encontro in encontros:
                count_encontros.append(encontro)
            if count_encontros:
                membros.append(mentor)
                grupos.append(count_encontros)

    return zip(membros, grupos)


def move_avaliacoes(avaliacoes_anteriores=[], observacoes_anteriores=[]):
    """Move avaliações anteriores para base de dados de Avaliações Velhas."""
    for avaliacao_velha in avaliacoes_anteriores:
        copia_avaliacao = Avaliacao_Velha()
        for field in avaliacao_velha.__dict__.keys():
            copia_avaliacao.__dict__[field] = avaliacao_velha.__dict__[field]
        copia_avaliacao.id = None
        copia_avaliacao.save()
        avaliacao_velha.delete()
    for observacao_velha in observacoes_anteriores:
        copia_observacao = Observacao_Velha()
        for field in observacao_velha.__dict__.keys():
            copia_observacao.__dict__[field] = observacao_velha.__dict__[field]
        copia_observacao.id = None
        copia_observacao.save()
        observacao_velha.delete()

def check_planos_de_orientacao(projetos, ano, semestre, PRAZO):
    # Verifica se todos os projetos do professor orientador têm o plano de orientação
    cor = 'b'
    itens = []
    atraso = 0
    today = datetime.date.today()

    evento = Evento.get_evento(sigla="IA", ano=ano, semestre=semestre)  # Início das aulas
    prazo = evento.endDate + datetime.timedelta(days=(PRAZO + 5))

    for projeto in projetos:
        documentos = Documento.objects.filter(tipo_documento__nome="Plano de Orientação", projeto=projeto)
        if not documentos.exists():
            itens.append(str(projeto))
            atraso = max(atraso, (today - prazo).days)
        else:
            documento = documentos.order_by("data").first()
            atraso_tmp = (documento.data.date() - prazo).days
            if documento.data.date() > prazo and atraso_tmp > atraso:
                atraso = atraso_tmp

    if not itens:
        cor = 'g'
    elif evento:
        if today < evento.endDate:
            cor = 'b'
        elif today > prazo:
            cor = 'r'
        else:
            cor = 'y'

    return {"planos_de_orientacao": {"cor": cor, "prazo": prazo, "itens": itens, "atraso": atraso}}


def check_relatos_quinzenais(projetos, ano, semestre, PRAZO):
    # Verifica se todos os projetos do professor orientador têm as avaliações dos relatos quinzenais
    cor = 'b'
    itens = []
    atraso = 0
    prazo = None
    today = datetime.date.today()
    for projeto in projetos:
        for evento, relatos, avaliados, _ in busca_relatos(projeto):
            if not evento or evento.em_prazo():  # Prazo para estudantes, assim ja deviam ter sido avaliados ou em vias de.
                continue
            if relatos:
                atraso_evento = 0
                for alocacao, relato in avaliados.items():
                    momento = relato[-1].momento_avaliacao
                    prazo_evento = evento.endDate + datetime.timedelta(days=PRAZO)

                    atraso_tmp = ((momento.date() if momento else today) - prazo_evento).days
                    atraso_evento = max(atraso_evento, atraso_tmp)

                    if relato[-1].avaliacao > -1 and cor not in ['r', 'y']:
                        cor = 'g'
                    elif relato[-1].avaliacao < 0 and today > prazo_evento:
                        cor = 'r'
                        itens.append(f"{evento} - {projeto.get_titulo_org()} - {alocacao.aluno.user.get_full_name()}")
                        if not prazo or prazo_evento < prazo:
                            prazo = prazo_evento
                    elif cor != 'r':
                        cor = 'y'
                        itens.append(f"{evento} - {projeto.get_titulo_org()} - {alocacao.aluno.user.get_full_name()}")
                        if not prazo or prazo_evento < prazo:
                            prazo = prazo_evento

                atraso += atraso_evento

            elif cor not in ['r', 'y']:
                cor = 'g'
    return {"relatos_quinzenais": {"cor": cor, "prazo": prazo, "itens": itens, "atraso": atraso}}

def check_avaliar_entregas(projetos, ano, semestre, PRAZO):
    def process_item(item, avals, docs, dias_passados, evento):
        nonlocal avaliar_entregas_cor
        nonlocal atraso
        nonlocal prazo
        atraso_local = 0
        for documento in docs:
            if avals:
                atraso_tmp = (avals.first().primeiro_momento.date() - evento.data_aval()).days - PRAZO
                if atraso_tmp > atraso_local:
                    atraso_local = atraso_tmp

                diff_entrega = (documento.data - avals.first().momento)
                if diff_entrega.total_seconds() > 0:
                    if avaliar_entregas_cor not in ['r', 'y']:
                        avaliar_entregas_cor = 'p'  # Refazer a avaliação
                    avaliar_entregas_itens.append(item["evento"])
                else:
                    if avaliar_entregas_cor == 'b':
                        avaliar_entregas_cor = 'g'
            else:

                atraso_tmp = dias_passados - PRAZO
                if atraso_tmp > atraso_local:
                    atraso_local = atraso_tmp

                if dias_passados > PRAZO:
                    avaliar_entregas_cor = 'r'
                    avaliar_entregas_itens.append(item["evento"])
                    if not prazo or (evento.data_aval() + datetime.timedelta(days=PRAZO)) < prazo:
                        prazo = evento.data_aval() + datetime.timedelta(days=PRAZO)
                else:
                    if avaliar_entregas_cor != 'r':
                        avaliar_entregas_cor = 'y'
                    avaliar_entregas_itens.append(item["evento"])
                    if not prazo or (evento.data_aval() + datetime.timedelta(days=PRAZO)) < prazo:
                        prazo = evento.data_aval() + datetime.timedelta(days=PRAZO)
        atraso += atraso_local

    avaliar_entregas_cor = 'b'
    avaliar_entregas_itens = []
    atraso = 0
    prazo = None
    composicoes = filtra_composicoes(Composicao.objects.filter(entregavel=True), ano, semestre)
    for projeto in projetos:
        entregas = filtra_entregas(composicoes, projeto)
        for item in entregas:
            evento = item.get("evento")
            if evento and evento.endDate:
                dias_passados = (datetime.date.today() - evento.data_aval()).days
                

                if dias_passados > 0 and item.get("composicao") and item["composicao"].exame:
                    if item["composicao"].exame.grupo:
                        process_item(item, item.get("avaliacoes"), item.get("documentos", []), dias_passados, evento)
                    else:
                        for values in (item.get("alocacoes") or {}).values():
                            process_item(item, values.get("avaliacoes"), values.get("documentos", []), dias_passados, evento)
    return {"avaliar_entregas": {"cor": avaliar_entregas_cor, "prazo": prazo, "itens": avaliar_entregas_itens, "atraso": atraso}}


def check_bancas_index(projetos, ano, semestre, PRAZO):
    # Verifica se todos os projetos do professor orientador têm os agendamentos das bancas
    cor = 'b'
    itens = []
    atraso = 0
    prazo = None
    tipos_de_banca = [("ERI", "BI"), ("ERF", "BF")]
    today = datetime.date.today()

    for projeto in projetos:
        for sigla_e, sigla_b in tipos_de_banca:
            evento = Evento.get_evento(sigla=sigla_e, ano=ano, semestre=semestre)
            if not evento:
                continue

            banca = Banca.objects.filter(projeto=projeto, tipo_evento__sigla=sigla_b).first()
            if banca:
                atraso_local = (banca.data_marcacao - evento.startDate).days + (PRAZO // 2)
            else:
                atraso_local = (today - evento.startDate).days + (PRAZO // 2)
            if atraso_local > 0:
                atraso += atraso_local

            days_diff = (evento.startDate - today).days
            
            if days_diff > (2 * PRAZO):
                continue
            if banca and cor not in ['r', 'y']:
                cor = 'g'
            else:
                if days_diff > (PRAZO//2) and cor != 'r':
                    cor = 'y'
                    if not prazo or (evento.startDate - datetime.timedelta(days=PRAZO//2)) < prazo:
                        prazo = evento.startDate - datetime.timedelta(days=PRAZO//2)
                else:
                    cor = 'r'
                    if not prazo or (evento.startDate - datetime.timedelta(days=PRAZO//2)) < prazo:
                        prazo = evento.startDate - datetime.timedelta(days=PRAZO//2)
                
                itens.append(f"{sigla_b} -> {projeto}")  # Banca de Projeto não agendada

    return {"bancas_index": {"cor": cor, "prazo": prazo, "itens": itens, "atraso": atraso}}


def check_avaliacoes_pares(projetos, ano, semestre, PRAZO):
    def verifica_pares(sigla, tipo, cor_atual):
        nonlocal prazo
        evento = Evento.get_evento(sigla=sigla, ano=ano, semestre=semestre)
        if not evento or (datetime.date.today() <= evento.startDate):
            return cor_atual, [], 0
        pendentes = []
        atraso_local = 0
        for projeto in projetos:
            atraso_aloc = 0
            for alocacao in Alocacao.objects.filter(projeto=projeto):
                if Pares.objects.filter(alocacao_de=alocacao, tipo=tipo).exists():
                    momento = (alocacao.avaliacao_intermediaria if tipo == 0 else alocacao.avaliacao_final)
                    if not momento:
                        pendentes.append(sigla + " -> " + str(projeto))
                        atraso_tmp = (datetime.date.today() - evento.endDate).days
                        atraso_aloc = max(atraso_aloc, atraso_tmp)
                        break
                    else:
                        atraso_tmp = (momento.date() - evento.endDate).days - PRAZO
                        atraso_aloc = max(atraso_aloc, atraso_tmp)
            atraso_local += atraso_aloc
                
        if not pendentes and cor_atual not in ['r', 'y']:
            return 'g', [], atraso_local
        if (datetime.date.today() - evento.endDate).days > PRAZO:
            if not prazo or (evento.endDate + datetime.timedelta(days=PRAZO)) < prazo:
                prazo = evento.endDate + datetime.timedelta(days=PRAZO)
            return 'r', pendentes, atraso_local
        if cor_atual != 'r':
            if not prazo or (evento.endDate + datetime.timedelta(days=PRAZO)) < prazo:
                prazo = evento.endDate + datetime.timedelta(days=PRAZO)
            return 'y', pendentes, atraso_local
        return cor_atual, pendentes, atraso_local

    cor, itens, atraso, prazo = 'b', [], 0, None
    for sigla, tipo in [("API", 0), ("APF", 1)]:
        cor, new_itens, novo_atraso = verifica_pares(sigla, tipo, cor)
        itens += new_itens
        atraso += novo_atraso
    return {"avaliacoes_pares": {"cor": cor, "prazo": prazo, "itens": itens, "atraso": atraso}}


def check_avaliar_bancas(user, ano, semestre, PRAZO):
    # Verifica se todas as bancas do semestre foram avaliadas
    cor = 'b'
    itens = []
    atraso = 0
    prazo = None
    
    bancas_0_1 = Banca.objects.filter(projeto__ano=ano, projeto__semestre=semestre, tipo_evento__sigla__in=("BI", "BF")).\
        filter(Q(membro1=user) | Q(membro2=user) | Q(membro3=user) | Q(projeto__orientador=user.professor)) # Interm ou Final
    
    bancas_2 = Banca.objects.filter( projeto__ano=ano, projeto__semestre=semestre, tipo_evento__sigla="F").\
        filter(Q(membro1=user) | Q(membro2=user) | Q(membro3=user)) # Falconi

    bancas_3 = Banca.objects.filter(alocacao__projeto__ano=ano, alocacao__projeto__semestre=semestre, tipo_evento__sigla="P").\
        filter(Q(membro1=user) | Q(membro2=user) | Q(membro3=user)) # Probation
    
    bancas = bancas_0_1 | bancas_2 | bancas_3


    for banca in bancas:

        if banca.alocacao:
            avaliacoes = Avaliacao2.objects.filter(alocacao=banca.alocacao, exame__sigla=banca.sigla, avaliador=user)
        else:
            avaliacoes = Avaliacao2.objects.filter(projeto=banca.projeto, exame__sigla=banca.sigla, avaliador=user)
        
        if not avaliacoes.exists():
            diff_data = (datetime.date.today() - banca.startDate.date()).days
            if banca.endDate and diff_data > PRAZO:
                cor = 'r'
                atraso += diff_data - PRAZO
                if not prazo or (banca.startDate.date() + datetime.timedelta(days=PRAZO)) < prazo:
                    prazo = banca.startDate.date() + datetime.timedelta(days=PRAZO)
            elif banca.endDate and diff_data >= 0 and cor != 'r':
                cor = 'y'
                if not prazo or (banca.startDate.date() + datetime.timedelta(days=PRAZO)) < prazo:
                    prazo = banca.startDate.date() + datetime.timedelta(days=PRAZO)
            itens.append(banca)
        elif cor not in ['r', 'y']:
            cor = 'g'
            atraso_local = (avaliacoes.first().primeiro_momento - banca.startDate).days - PRAZO
            if atraso_local > 0:
                atraso += atraso_local

    return {"avaliar_bancas": {"cor": cor, "prazo": prazo, "itens": itens, "atraso": atraso}}


def ver_pendencias_professor(user, ano, semestre):
    PRAZO = int(get_object_or_404(Configuracao).prazo_avaliar)  # prazo para preenchimentos de avaliações
    PRAZO_BANCA = int(get_object_or_404(Configuracao).prazo_avaliar_banca)  # prazo para preenchimento de avaliações de bancas
    context = {}
    if user.eh_prof_a:  # Professor ou Administrador
        projetos = Projeto.objects.filter(orientador=user.professor, ano=ano, semestre=semestre)
        if projetos:
            context.update(check_planos_de_orientacao(projetos, ano, semestre, PRAZO))
            context.update(check_relatos_quinzenais(projetos, ano, semestre, PRAZO))
            context.update(check_avaliar_entregas(projetos, ano, semestre, PRAZO))
            context.update(check_bancas_index(projetos, ano, semestre, PRAZO))
            context.update(check_avaliacoes_pares(projetos, ano, semestre, PRAZO))
        context.update(check_avaliar_bancas(user, ano, semestre, PRAZO_BANCA))
    return context



def mensagem_edicao_banca(banca, atualizada=False, excluida=False, enviar=False, bloquear_interseccao=True, request=None, atualizacao=None, gerar_meet=False):

    subject = "Capstone | Banca - " + banca.tipo_evento.nome + " "
    if excluida:
        subject += " - Cancelada"
    else:
        subject += " - Atualizada" if atualizada else "Agendada"

    projeto = banca.get_projeto()
    if banca.alocacao:
        subject += " - Estudante: " + banca.alocacao.aluno.user.get_full_name()
    if projeto and projeto.organizacao:
        subject += " [" + projeto.organizacao.nome + "] " + projeto.get_titulo()

    # Administradores já podem agendar bancas intersectadas em editar_banca, então não bloqueia o envio aqui.
    BLOQUEAR = bloquear_interseccao
    configuracao = get_object_or_404(Configuracao)
    interseccao = False
    if not excluida:
        if calcula_interseccao_bancas(banca, banca.startDate, banca.endDate, configuracao.limite_salas_bancas):
            interseccao = True
            if BLOQUEAR:
                return f"Mais de {configuracao.limite_salas_bancas} bancas agendadas para o mesmo horário! Agendamento não realizado."

    recipient_list = []
    membros = banca.membros()

    recipient_list.extend(membro.email for membro in membros)
    if banca.alocacao:  # Probation
        recipient_list.append(banca.alocacao.aluno.user.email)
    elif projeto:
        recipient_list.extend(alocacao.aluno.user.email for alocacao in projeto.alocacao_set.all())
    if configuracao.coordenacao:
        recipient_list.append(configuracao.coordenacao.user.email)
    if configuracao.operacao:
        recipient_list.append(configuracao.operacao.email)

    if projeto:
        link = settings.SERVER + reverse("projeto_infos", args=[projeto.id])
    else:
        link = None

    organizer_email = None
    organizer_name = None
    if projeto and projeto.orientador and projeto.orientador.user and projeto.orientador.user.email:
        organizer_email = projeto.orientador.user.email
        organizer_name = projeto.orientador.user.get_full_name()

    if gerar_meet and not excluida:
        join_url = _sync_banca_google_calendar(
            banca, subject, recipient_list, organizer_email=organizer_email,
            organizer_name=organizer_name, gerar_meet=True,
        )
        if not join_url:
            return "A banca foi salva, mas não foi possível gerar o Google Meet. Nenhum convite foi enviado; edite a banca e tente novamente."
        banca.link = join_url
        banca.save(update_fields=["link"])
        if atualizacao is not None and "Link" not in atualizacao:
            atualizacao.append("Link")
        if not _sync_banca_google_calendar(
            banca, subject, recipient_list, organizer_email=organizer_email,
            organizer_name=organizer_name,
        ):
            return "A banca e o link do Google Meet foram salvos, mas não foi possível atualizar o evento no calendário. Nenhum convite foi enviado."

    context_carta = {
        "banca": banca,
        "atualizada": atualizada,
        "excluida": excluida,
        "enviar": enviar,
        "projeto": projeto,
        "link": link,
        "interseccao": interseccao,
        "orientador": projeto.orientador if projeto else None,
        "membros": membros,
        "request": request,
        "atualizacao": atualizacao,
    }

    mensagem = render_message("Agendamento Banca", context_carta, urlize=False)

    error = None

    if enviar:
        reply_to = None
        if organizer_email:
            reply_to = [organizer_email]

        calendar_invite = _calendar_invite_banca(
            banca=banca,
            subject=subject,
            recipient_list=recipient_list,
            mensagem=mensagem,
            atualizada=atualizada,
            excluida=excluida,
            organizer_email=organizer_email,
            organizer_name=organizer_name,
        )

        # Sincroniza também no calendário oficial da conta de serviço
        # mantendo o orientador como responsável textual/organizacional.
        _sync_banca_google_calendar(
            banca=banca,
            subject=subject,
            recipient_list=recipient_list,
            excluida=excluida,
            organizer_email=organizer_email,
            organizer_name=organizer_name,
        )

        error = email(subject, recipient_list, mensagem, calendar_invite=calendar_invite, reply_to=reply_to)
        
        if calendar_invite:
            banca.calendar_uid = calendar_invite.get("uid")
            banca.calendar_sequence = calendar_invite.get("sequence", banca.calendar_sequence)
            banca.calendar_last_method = calendar_invite.get("method")
            banca.calendar_last_sent_at = timezone.now()
            banca.save(update_fields=[
                "calendar_uid",
                "calendar_sequence",
                "calendar_last_method",
                "calendar_last_sent_at",
            ])

    return error



def mensagem_convite_encontro(encontro, atualizada=False, excluida=False, enviar=False):

    configuracao = get_object_or_404(Configuracao)

    tema = encontro.tematica.nome if encontro.tematica else "Encontro"
    status = "Cancelada" if excluida else "Atualizada" if atualizada else "Agendada"
    subject = f"Capstone | Mentoria - {tema} - {status}"

    projeto = encontro.get_projeto()
    if projeto:
        subject += " [" + projeto.organizacao.nome + "] " + projeto.get_titulo()
        link = settings.SERVER + reverse("projeto_infos", args=[projeto.id])
        form_feedback = settings.SERVER + reverse("encontro_feedback", args=[encontro.id])
    else:
        link = None

    recipient_list = []
    recipient_list_facilitador = []
    recipient_list_estudantes = []
    if encontro.facilitador and encontro.facilitador.email:
        recipient_list.append(encontro.facilitador.email)
        recipient_list_facilitador.append(encontro.facilitador.email)
    if projeto and projeto.alocacao_set.exists():
        recipient_list.extend(alocacao.aluno.user.email for alocacao in projeto.alocacao_set.all())
        recipient_list_estudantes.extend(alocacao.aluno.user.email for alocacao in projeto.alocacao_set.all())
    if configuracao.coordenacao:
        recipient_list.append(configuracao.coordenacao.user.email)

    if enviar:
        reply_to = None
        organizer_email = None
        organizer_name = None
        if projeto and projeto.orientador and projeto.orientador.user and projeto.orientador.user.email:
            organizer_email = "pfeinsper@gmail.com"
            organizer_name = "Capstone Insper"
            reply_to = [organizer_email]

        if not excluida and not encontro.link:
            if not gerar_meet_encontro(encontro, subject=subject, recipient_list=recipient_list):
                return "Não foi possível gerar o Google Meet para a mentoria; nenhum convite foi enviado."

        context_carta = {
            "encontro": encontro,
            "projeto": projeto,
            "atualizada": atualizada,
            "excluida": excluida,
            "enviar": enviar,
            "link": link,
            "form_feedback": form_feedback,
        }

        calendar_invite = _calendar_invite_encontro(
            encontro=encontro,
            subject=subject,
            recipient_list=recipient_list,
            atualizada=atualizada,
            excluida=excluida,
            organizer_email=organizer_email,
            organizer_name=organizer_name,
        )

        mensagem_facilitador = render_message("Convite Mentoria Facilitador", context_carta, urlize=False)
        mensagem_estudantes = render_message("Convite Mentoria Estudantes", context_carta, urlize=False)
        error = email(subject, recipient_list_facilitador, mensagem_facilitador, calendar_invite=calendar_invite, reply_to=reply_to)
        error_estudantes = email(subject, recipient_list_estudantes, mensagem_estudantes, calendar_invite=calendar_invite, reply_to=reply_to)

        if calendar_invite:
            encontro.calendar_uid = calendar_invite.get("uid")
            encontro.calendar_sequence = calendar_invite.get("sequence", encontro.calendar_sequence)
            encontro.calendar_last_method = calendar_invite.get("method")
            encontro.calendar_last_sent_at = timezone.now()
            encontro.save(update_fields=[
                "calendar_uid",
                "calendar_sequence",
                "calendar_last_method",
                "calendar_last_sent_at",
            ])
    
        return error or error_estudantes
        


# Mensagem preparada para o orientador/coordenador
def mensagem_orientador(banca, geral=False):

    exame = get_object_or_404(Exame, sigla=banca.sigla)
    composicao = Composicao.objects.filter(exame=exame, data_inicial__lte=banca.startDate).order_by("-data_inicial").first()
    if not composicao:
        return None
    objetivos = composicao.pesos.all()
    objetivos_individuais = []
    if not banca.alocacao and banca.sigla == "BI":
        exame_individual = get_object_or_404(Exame, sigla="BII")
        composicao_individual = Composicao.objects.filter(exame=exame_individual, data_inicial__lte=banca.startDate).order_by("-data_inicial").first()
        if composicao_individual:
            objetivos_individuais = composicao_individual.pesos.all()
    elif not banca.alocacao and banca.sigla == "BF":
        exame_individual = get_object_or_404(Exame, sigla="BFI")
        composicao_individual = Composicao.objects.filter(exame=exame_individual, data_inicial__lte=banca.startDate).order_by("-data_inicial").first()
        if composicao_individual:
            objetivos_individuais = composicao_individual.pesos.all()
    
    projeto = banca.get_projeto()

    if not projeto:
        return None

    # Buscando Avaliadores e Avaliações
    avaliadores = {}
    for objetivo in objetivos:
        avaliacoes = Avaliacao2.objects.filter(projeto=projeto, objetivo=objetivo, exame=exame)
        if banca.alocacao:  # Caso de probation
            avaliacoes = avaliacoes.filter(alocacao=banca.alocacao)
        else:
            # Para BI/BF/F sem alocacao, este bloco representa conceitos gerais do grupo.
            avaliacoes = avaliacoes.filter(alocacao__isnull=True)

        avaliacoes = avaliacoes.order_by("avaliador", "-momento")

        for avaliacao in avaliacoes:
            if avaliacao.avaliador not in avaliadores:
                avaliadores[avaliacao.avaliador] = {}
            if objetivo not in avaliadores[avaliacao.avaliador]:
                avaliadores[avaliacao.avaliador][objetivo] = avaliacao
                avaliadores[avaliacao.avaliador]["momento"] = avaliacao.momento

    # Para BI/BF, adiciona as avaliacoes individuais separadas por estudante.
    if not banca.alocacao and banca.sigla in ["BI", "BF"] and objetivos_individuais:
        for objetivo_individual in objetivos_individuais:
            avaliacoes_individuais = Avaliacao2.objects.filter(
                projeto=projeto,
                objetivo=objetivo_individual,
                exame=exame_individual,
                alocacao__isnull=False,
            ).order_by("avaliador", "alocacao", "-momento")

            for avaliacao in avaliacoes_individuais:
                if avaliacao.avaliador not in avaliadores:
                    avaliadores[avaliacao.avaliador] = {}
                if "avaliacoes_individuais" not in avaliadores[avaliacao.avaliador]:
                    avaliadores[avaliacao.avaliador]["avaliacoes_individuais"] = {}
                if avaliacao.alocacao not in avaliadores[avaliacao.avaliador]["avaliacoes_individuais"]:
                    avaliadores[avaliacao.avaliador]["avaliacoes_individuais"][avaliacao.alocacao] = {}
                if objetivo_individual not in avaliadores[avaliacao.avaliador]["avaliacoes_individuais"][avaliacao.alocacao]:
                    avaliadores[avaliacao.avaliador]["avaliacoes_individuais"][avaliacao.alocacao][objetivo_individual] = avaliacao

    observacoes = Observacao.objects.filter(projeto=projeto, exame=exame).order_by("avaliador", "-momento")
    if banca.alocacao:
        observacoes = observacoes.filter(alocacao=banca.alocacao)

    for observacao in observacoes:
        if observacao.avaliador not in avaliadores:
            avaliadores[observacao.avaliador] = {}  # Não devia acontecer isso
        if "observacoes_orientador" not in avaliadores[observacao.avaliador]:
            avaliadores[observacao.avaliador]["observacoes_orientador"] = observacao.observacoes_orientador
        if "observacoes_estudantes" not in avaliadores[observacao.avaliador]:
            avaliadores[observacao.avaliador]["observacoes_estudantes"] = observacao.observacoes_estudantes

    resumo_banca = coleta_resumo_notas_bancas(avaliadores)

    context_carta = {
        "banca": banca,
        "objetivos": objetivos,
        "projeto": projeto,
        "resumo_banca": resumo_banca,
    }
    if geral:
        message = render_message("Informe Geral de Avaliação de Banca", context_carta)
    else:
        message = render_message("Informe de Avaliação de Banca", context_carta)
    
    return message


def get_edicoes_orientador(orientador, configuracao_ate):
    """Função usada para recuperar todas as edições de orientação de um professor."""

    pares = Projeto.objects.filter(orientador=orientador).values("ano", "semestre")

    edicoes = []
    ano, semestre = None, None
    for pair in pares.distinct("ano", "semestre"):
        ano = pair.get("ano")
        semestre = pair.get("semestre")
        if ano == None or semestre == None:
            continue
        edicoes.append(f"{ano}.{semestre}")
        if ano == configuracao_ate.ano and semestre == configuracao_ate.semestre:
            break

    return edicoes, ano, semestre


def bloqueia_avaliacao(documentos, evento):
    """Bloqueia avaliação se estiver atrasado ou sem documentos."""
    hoje = datetime.datetime.now()
    primeiro_documento = documentos.first()  # primeiro é o último entregue por data
    atrasado = hoje.date() > evento.endDate  # USADO PARA BLOQUEAR NOTAS EM OBJETIVOS DE APRENDIZAGEM
    sem_documentos = False
    if primeiro_documento and primeiro_documento.atraso_tolerado:
        atrasado = False
    if atrasado:
        if primeiro_documento:
            if primeiro_documento.data and primeiro_documento.data.date() <= evento.endDate:  # Entregue até a data limite
                atrasado = False
        else:
            sem_documentos = True  # Documentos já deveriam ter sido entregues
    return atrasado, sem_documentos