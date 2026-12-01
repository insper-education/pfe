# Baseado em: https://medium.com/@keagileageek/putting-a-django-site-in-maintenance-mode-creating-a-django-maintenance-mode-middleware-7c5474f62491

from django.shortcuts import reverse, redirect
from django.conf import settings
from django.http import HttpResponse
import logging

logger = logging.getLogger("django")

# Rotinas para exibir página de manutenção em alguma emergência
class MaintenanceModeMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.META.get('PATH_INFO', "")

        # Evita acessar sessão/autenticação em rotas de arquivos.
        file_prefixes = (
            '/arquivos/',
            settings.STATIC_URL,
            settings.MEDIA_URL,
            '/favicon.ico',
        )
        if any(prefix and path.startswith(prefix) for prefix in file_prefixes):
            return self.get_response(request)

        if (request.user.is_authenticated and request.user.tipo_de_usuario!=4) and settings.MAINTENANCE_MODE and path!=reverse("manutencao"):
            response = redirect(reverse("manutencao"))
        elif (request.user.is_authenticated and request.user.tipo_de_usuario!=4) and (not settings.MAINTENANCE_MODE) and path==reverse("manutencao"):
            response = redirect(reverse("index"))
        else:
            response = self.get_response(request)
        return response


class UploadSizeValidationMiddleware:
    """Middleware para validar tamanho de uploads antes de processar.
    
    Usa Configuracao.maxMB_filesize como limite real (configurável no admin).
    FILE_UPLOAD_MAX_MEMORY_SIZE apenas controla o quanto fica em RAM vs disco.
    """
    
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Validar tamanho de upload para rotas que aceitam uploads
        if request.method == 'POST' and 'arquivo' in request.FILES or 'CONTENT_LENGTH' in request.META:
            path = request.META.get('PATH_INFO', '')
            upload_paths = (
                '/organizacoes/adiciona_documento',
                '/estudantes/adiciona_documento',
                '/projetos/adiciona_documento',
            )
            
            if any(path.startswith(p) for p in upload_paths):
                content_length_header = request.META.get('CONTENT_LENGTH')
                if content_length_header:
                    try:
                        content_length = int(content_length_header)
                        
                        # Obter limite configurado do banco de dados
                        from projetos.models import Configuracao
                        configuracao = Configuracao.objects.only("maxMB_filesize").first()
                        
                        if configuracao:
                            max_size_bytes = configuracao.maxMB_filesize * 1048576
                        else:
                            # Fallback: 1.0 GB se não tiver configuração
                            max_size_bytes = 1000 * 1048576
                        
                        # Admin (tipo 4) pode fazer upload ilimitado
                        if content_length > max_size_bytes and getattr(request.user, "tipo_de_usuario", None) != 4:
                            max_mb = max_size_bytes / 1048576
                            logger.warning(
                                "Upload rejected at middleware | user_id=%s | path=%s | size=%s bytes | max=%s MB",
                                getattr(request.user, "id", "anonymous"),
                                path,
                                content_length,
                                int(max_mb),
                            )
                            return HttpResponse(
                                f"<h1>Erro: Arquivo muito grande</h1><p>Tamanho máximo permitido: {int(max_mb)}MB</p>",
                                status=413,
                                content_type="text/html"
                            )
                    except (ValueError, TypeError):
                        pass
        
        response = self.get_response(request)
        return response