from rest_framework import viewsets, permissions
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from django.core.mail import EmailMultiAlternatives
from django.db import models, transaction
from django.db.models.functions import Coalesce
from rest_framework.views import APIView
from django.http import JsonResponse
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
import base64
import re
from urllib.parse import urlparse, unquote

from django.conf import settings
from django.core.files.storage import default_storage

from .models import (
    Usuario, Empresa, Responsable, TrabajoMaestranza, MaterialUsado, FotoTrabajo,
    ComentarioTrabajo, SolicitudMaterial, Maquina, ReservaMaquina, ProductoFerreteria, PedidoFerreteria, ItemPedidoFerreteria,
    ProductoFlexible, FlexibleDetalle, ProductoGas, PedidoGas, ItemPedidoGas, Cotizacion, TareaAgenda,
    PushSubscription, CategoriaMaquina, HistorialEliminacion,
    EtapaProyecto, EntradaBitacora, ArchivoBitacora, avance_por_etapas
)
from .serializers import (
    UsuarioSerializer, UsuarioCreateSerializer, EmpresaSerializer, ResponsableSerializer,
    TrabajoMaestranzaSerializer, MaterialUsadoSerializer, ComentarioTrabajoSerializer,
    SolicitudMaterialSerializer, MaquinaSerializer, ReservaMaquinaSerializer,
    ProductoFerreteriaSerializer, PedidoFerreteriaSerializer, ItemPedidoFerreteriaSerializer,
    ProductoFlexibleSerializer, FlexibleDetalleSerializer, ProductoGasSerializer, PedidoGasSerializer, ItemPedidoGasSerializer,
    CotizacionSerializer, TareaAgendaSerializer, CategoriaMaquinaSerializer, HistorialEliminacionSerializer,
    EntradaBitacoraSerializer
)
from .push_utils import enviar_push
from .background import en_segundo_plano
from . import google_drive
import logging

logger = logging.getLogger(__name__)


class EsAdmin(permissions.BasePermission):
    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.rol == 'ADMIN'

# Las solicitudes de material sueltas (sin trabajo) siempre se muestran; las
# anexas a un trabajo que está en la papelera se ocultan junto con él.
SOLICITUD_SIN_TRABAJO_EN_PAPELERA = (
    models.Q(trabajo__isnull=True) | models.Q(trabajo__eliminado_en__isnull=True)
)


def _registrar_eliminacion(request, tipo, descripcion, detalle=None):
    """Guarda una fila en el historial justo antes de borrar el objeto real."""
    usuario = request.user if getattr(request, 'user', None) and request.user.is_authenticated else None
    HistorialEliminacion.objects.create(
        tipo=tipo,
        descripcion=descripcion[:255],
        detalle=detalle or {},
        eliminado_por=usuario,
    )


class RegistraEliminacionMixin:
    """
    Mixin para ViewSets: cada vez que se elimina un objeto vía
    DELETE /recurso/<id>/, deja una fila en HistorialEliminacion antes de
    borrarlo. El ViewSet que lo use define:
      - historial_tipo: nombre legible del tipo (ej. 'Empresa')
      - historial_descripcion(instance): texto legible de qué se borró
      - historial_detalle(instance): (opcional) datos extra a guardar
    """
    historial_tipo = None

    def historial_descripcion(self, instance):
        return str(instance)

    def historial_detalle(self, instance):
        return {}

    def perform_destroy(self, instance):
        _registrar_eliminacion(
            self.request,
            tipo=self.historial_tipo or instance.__class__.__name__,
            descripcion=self.historial_descripcion(instance),
            detalle=self.historial_detalle(instance),
        )
        instance.delete()


class PapeleraMixin(RegistraEliminacionMixin):
    """
    Mixin para ViewSets de modelos con papelera (campos eliminado_en /
    eliminado_por y managers objects/todos):
      - DELETE /recurso/<id>/                      -> manda a la papelera
      - GET    /recurso/papelera/                  -> lista la papelera
      - POST   /recurso/<id>/restaurar/            -> la saca de la papelera
      - DELETE /recurso/<id>/eliminar_definitivo/  -> borrado real (queda en el historial)
    El get_queryset del ViewSet debe devolver get_queryset_papelera() cuando
    self.en_papelera() es True, y las acciones deben quedar solo para admin.
    """
    ACCIONES_PAPELERA = ('papelera', 'restaurar', 'eliminar_definitivo')

    def en_papelera(self):
        return self.action in self.ACCIONES_PAPELERA

    def get_queryset_papelera(self):
        modelo = self.get_serializer_class().Meta.model
        if self.request.user.rol != 'ADMIN':
            return modelo.todos.none()
        return modelo.todos.filter(
            eliminado_en__isnull=False
        ).select_related('eliminado_por').order_by('-eliminado_en')

    def perform_destroy(self, instance):
        # .update() en vez de save(): no dispara la lógica del save() del modelo.
        type(instance).todos.filter(pk=instance.pk).update(
            eliminado_en=timezone.now(), eliminado_por=self.request.user
        )

    @action(detail=False, methods=['get'])
    def papelera(self, request):
        return Response(self.get_serializer(self.get_queryset(), many=True).data)

    @action(detail=True, methods=['post'])
    def restaurar(self, request, pk=None):
        obj = self.get_object()
        type(obj).todos.filter(pk=obj.pk).update(eliminado_en=None, eliminado_por=None)
        obj.refresh_from_db()
        return Response(self.get_serializer(obj).data)

    @action(detail=True, methods=['delete'])
    def eliminar_definitivo(self, request, pk=None):
        # Borrado real: queda registrado en el Historial de eliminaciones.
        super().perform_destroy(self.get_object())
        return Response(status=204)


# URL pública donde queda alojado el logo (reemplaza por la ruta real una vez que lo subas)
LOGO_URL = 'https://araratchile.com/wp-content/uploads/2023/02/Logos-16-1536x521.png'

# Ferretería Industrial (INSUMOS): destinatarios específicos.
# El "reply_to" es la cuenta a la que le debe llegar si el destinatario responde el correo.
FERRETERIA_INSUMOS_FROM_EMAIL = 'notificaciones@araratchile.com'  # usado como reply_to
FERRETERIA_INSUMOS_JEFE_EMAIL = 'ventasapp@araratchile.com'
FERRETERIA_INSUMOS_VENDEDOR_EMAIL = 'fdonoso@aco.cl'

FACTURACION_EMAIL = 'facturacionapp@araratchile.com'

# Repuestos industriales (REPUESTOS): destinatario (como estaba)
REPUESTOS_FROM_EMAIL = 'notificaciones@araratchile.com'  # usado como reply_to
REPUESTOS_JEFE_EMAIL = 'ventasrepuestos@araratchile.com'

def health_check(request):
    return JsonResponse({"status": "ok"})


@en_segundo_plano
def _notificar_admins_push(titulo, cuerpo, url='/admin'):
    """
    Manda un push a todos los usuarios ADMIN que tengan al menos una
    suscripción activa. Es el equivalente push de
    Usuario.objects.filter(rol='ADMIN') que ya usás para los emails a admins.
    """
    admins = Usuario.objects.filter(rol='ADMIN')
    for admin in admins:
        enviar_push(admin, titulo, cuerpo, url)


@en_segundo_plano
def _notificar_responsables(trabajo):
    """
    Envía un correo (HTML + texto plano) al email de la empresa y a todos
    los responsables de la empresa del cliente cuando un trabajo se marca
    como Terminado. Si algo falla (SMTP caído, sin destinatarios, etc.) no
    bloquea el flujo del trabajo.
    """
    empresa = trabajo.cliente.empresa if trabajo.cliente else None

    destinatarios = set()

    if trabajo.cliente and trabajo.cliente.email:
        destinatarios.add(trabajo.cliente.email)

    if trabajo.responsable and trabajo.responsable.email:
        destinatarios.add(trabajo.responsable.email)

    if not destinatarios:
        return

    destinatarios = list(destinatarios)

    nombre_responsable = trabajo.responsable.nombre if trabajo.responsable else 'tu empresa'
    categoria = trabajo.get_categoria_display()
    asunto = f'Trabajo #{trabajo.correlativo} completado — Ararat'

    mensaje_intro = (
        f'Te escribo para informarte que hemos finalizado '
        f'el trabajo solicitado por {nombre_responsable}.'
    )

    texto_plano = (
        f'Hola,\n\n'
        f'{mensaje_intro}\n\n'
        f'Descripción: {trabajo.descripcion}\n\n'
        f'Ingresa al sistema para elegir retiro o despacho: https://app.araratchile.com\n\n'
        f'Ararat Estructuras Metálicas'
    )

    html = f'''
    <html>
    <body style="margin:0; padding:0; background-color:#f3f4f6; font-family: Arial, Helvetica, sans-serif;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color:#f3f4f6; padding:24px 0;">
        <tr>
          <td align="center">
            <table role="presentation" width="480" cellpadding="0" cellspacing="0" style="background-color:#ffffff; border-radius:8px; overflow:hidden; box-shadow:0 1px 3px rgba(0,0,0,0.1);">
              <tr>
                <td style="background-color:#0f0f0f; padding:18px 24px;">
                  <table role="presentation" cellpadding="0" cellspacing="0">
                    <tr>
                      <td style="vertical-align:middle; padding-right:12px;">
                        <img src="{LOGO_URL}" alt="Ararat" height="48" style="display:block; height:48px; width:auto;">
                      </td>
                      <td style="vertical-align:middle;">
                        <span style="color:#ffffff; font-size:16px; font-weight:bold;">NOTIFICACION DE SOLICITUD</span>
                      </td>
                    </tr>
                  </table>
                </td>
              </tr>
              <tr>
                <td style="background-color:#be1e1e; height:4px; font-size:0; line-height:0;">&nbsp;</td>
              </tr>
              <tr>
                <td style="padding:28px 24px;">
                  <p style="margin:0 0 16px 0; font-size:20px; color:#111827;">{empresa.nombre}:</p>
                  <p style="margin:0 0 20px 0; font-size:15px; color:#111827; line-height:1.5;">
                    {mensaje_intro}
                  </p>
                  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color:#f9fafb; border:1px solid #e5e7eb; border-radius:6px; margin-bottom:20px;">
                    <tr>
                      <td style="padding:14px 16px; width:52px; vertical-align:top;">
                        <table role="presentation" cellpadding="0" cellspacing="0">
                          <tr>
                            <td style="background-color:#e0e7ff; border-radius:4px; padding:4px 8px;">
                              <span style="font-size:13px; font-weight:bold; color:#1e3a8a; white-space:nowrap;">
                                #{trabajo.correlativo}
                              </span>
                            </td>
                          </tr>
                        </table>
                      </td>
                      <td style="padding:14px 16px 14px 0; vertical-align:top;">
                        <p style="margin:0 0 2px 0; font-size:13px; color:#6b7280; text-transform:uppercase; font-weight:bold;">
                          {categoria}
                        </p>
                        <p style="margin:0 0 6px 0; font-size:13px; color:#374151; font-weight:bold;">
                          {empresa.nombre}
                        </p>
                        <p style="margin:0; font-size:14px; color:#111827;">
                          {trabajo.descripcion}
                        </p>
                      </td>
                    </tr>
                  </table>
                  <p style="margin:0 0 24px 0; font-size:14px; color:#374151; line-height:1.5;">
                    Ingresa al sistema para elegir cómo quieres recibirlo (Retiro en local o Despacho).
                  </p>
                  <table role="presentation" cellpadding="0" cellspacing="0">
                    <tr>
                      <td style="background-color:#1e3a8a; border-radius:6px;">
                        <a href="https://app.araratchile.com" target="_blank"
                           style="display:inline-block; padding:12px 24px; font-size:14px; font-weight:bold; color:#ffffff; text-decoration:none;">
                          Ir al sistema
                        </a>
                      </td>
                    </tr>
                  </table>
                </td>
              </tr>
              <tr>
                <td style="background-color:#f9fafb; padding:16px 24px; border-top:1px solid #e5e7eb;">
                  <p style="margin:0; font-size:12px; color:#9ca3af;">
                    Ararat Estructuras Metálicas SPA &middot; La Rinconada de Huelquén Sitio 4 Lote B, Paine<br>
                    Este es un correo automático, no es necesario responderlo.
                  </p>
                </td>
              </tr>
            </table>
          </td>
        </tr>
      </table>
    </body>
    </html>
    '''

    try:
        email = EmailMultiAlternatives(
            subject=asunto,
            body=texto_plano,
            from_email=None,
            to=destinatarios,
        )
        email.attach_alternative(html, 'text/html')
        email.send(fail_silently=True)
    except Exception:
        pass

    if trabajo.cliente:
        enviar_push(
            trabajo.cliente,
            f'Trabajo #{trabajo.correlativo} completado',
            'Elige retiro o despacho para tu pedido.',
            '/cliente'
        )

@en_segundo_plano
def _notificar_reserva_maquina(reserva):
    """
    Envía un correo al cliente que hizo la reserva y al responsable
    indicado, confirmando la solicitud de arriendo y mostrando quién la pidió.
    """
    destinatarios = set()
    if reserva.cliente.email:
        destinatarios.add(reserva.cliente.email)
    if reserva.responsable and reserva.responsable.email:
        destinatarios.add(reserva.responsable.email)

    if not destinatarios:
        return

    destinatarios = list(destinatarios)
    nombre_responsable = reserva.responsable.nombre if reserva.responsable else 'Sin especificar'
    fecha_aceptacion_fmt = (
        reserva.fecha_aceptacion_terminos.strftime('%d/%m/%Y %H:%M')
        if reserva.fecha_aceptacion_terminos else 'No registrada'
    )
    if reserva.modalidad_entrega == 'DESPACHO':
        modalidad_label = f'Despacho — {reserva.direccion_entrega}' if reserva.direccion_entrega else 'Despacho'
    else:
        modalidad_label = 'Retiro en local'
    total = reserva.precio_neto

    fecha_inicio_fmt = reserva.fecha_inicio.strftime('%d/%m/%Y')
    fecha_fin_fmt = reserva.fecha_fin.strftime('%d/%m/%Y')

    texto_plano = (
        f'Hola,\n\n'
        f'Se registró tu solicitud de arriendo de {reserva.maquina.nombre}.\n\n'
        f'Desde: {fecha_inicio_fmt}\n'
        f'Hasta: {fecha_fin_fmt}\n'
        f'Solicitado por: {nombre_responsable}\n'
        f'Modalidad: {modalidad_label}\n'
        f'Términos y condiciones: aceptados por {nombre_responsable} el {fecha_aceptacion_fmt} hrs.\n'
        + (f'Total + IVA: ${total:,.0f}'.replace(',', '.') + '\n\n' if total is not None else '\n')
        + f'Queda pendiente de aprobación. Puedes revisar el estado en https://app.araratchile.com\n\n'
        f'Ararat Estructuras Metálicas'
    )

    celda_borde = 'padding:8px 12px; border:1px solid #d1d5db; text-align:left;'
    fila_total_html = (
        f'<tr><td style="{celda_borde} font-weight:bold;">Total + IVA</td>'
        f'<td style="{celda_borde} font-weight:bold;">${total:,.0f}</td></tr>'.replace(',', '.')
        if total is not None else ''
    )

    html = f'''
    <html>
    <body style="margin:0; padding:0; background-color:#f3f4f6; font-family: Arial, Helvetica, sans-serif;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color:#f3f4f6; padding:24px 0;">
        <tr>
          <td align="center">
            <table role="presentation" width="480" cellpadding="0" cellspacing="0" style="background-color:#ffffff; border-radius:8px; overflow:hidden; box-shadow:0 1px 3px rgba(0,0,0,0.1);">
              <tr>
                <td style="background-color:#0f0f0f; padding:18px 24px;">
                  <table role="presentation" cellpadding="0" cellspacing="0">
                    <tr>
                      <td style="vertical-align:middle; padding-right:12px;">
                        <img src="{LOGO_URL}" alt="Ararat" height="48" style="display:block; height:48px; width:auto;">
                      </td>
                      <td style="vertical-align:middle;">
                        <span style="color:#ffffff; font-size:16px; font-weight:bold;">SOLICITUD DE ARRIENDO</span>
                      </td>
                    </tr>
                  </table>
                </td>
              </tr>
              <tr>
                <td style="background-color:#be1e1e; height:4px; font-size:0; line-height:0;">&nbsp;</td>
              </tr>
              <tr>
                <td style="padding:24px;">
                  <p style="margin:0 0 16px 0; font-size:15px; color:#111827;">
                    Se registró la solicitud de arriendo de <strong>{reserva.maquina.nombre}</strong>.
                  </p>
                  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse; margin:0 0 16px 0;">
                    <tr><td style="{celda_borde} font-weight:bold; width:40%;">Desde</td><td style="{celda_borde}">{fecha_inicio_fmt}</td></tr>
                    <tr><td style="{celda_borde} font-weight:bold;">Hasta</td><td style="{celda_borde}">{fecha_fin_fmt}</td></tr>
                    <tr><td style="{celda_borde} font-weight:bold;">Solicitado por</td><td style="{celda_borde}">{nombre_responsable}</td></tr>
                    <tr><td style="{celda_borde} font-weight:bold;">Modalidad</td><td style="{celda_borde}">{modalidad_label}</td></tr>
                    <tr><td style="{celda_borde} font-weight:bold;">Términos y condiciones</td><td style="{celda_borde}">Aceptados el {fecha_aceptacion_fmt}</td></tr>
                    {fila_total_html}
                  </table>
                  <p style="margin:0; font-size:13px; color:#6b7280;">
                    Queda pendiente de aprobación por parte de Ararat.
                  </p>
                </td>
              </tr>
              <tr>
                <td style="background-color:#f9fafb; padding:16px 24px; border-top:1px solid #e5e7eb;">
                  <p style="margin:0; font-size:12px; color:#9ca3af;">
                    Ararat Estructuras Metálicas SPA &middot; La Rinconada de Huelquén Sitio 4 Lote B, Paine<br>
                    Este es un correo automático, no es necesario responderlo.
                  </p>
                </td>
              </tr>
            </table>
          </td>
        </tr>
      </table>
    </body>
    </html>
    '''

    try:
        email = EmailMultiAlternatives(
            subject=f'Solicitud de arriendo — {reserva.maquina.nombre}',
            body=texto_plano,
            from_email=None,
            to=destinatarios,
        )
        email.attach_alternative(html, 'text/html')
        email.send(fail_silently=True)
    except Exception:
        pass

    # Push a los admins: es a ellos a quienes les corresponde aprobar/rechazar
    _notificar_admins_push(
        'Nueva solicitud de arriendo',
        f'{reserva.maquina.nombre} — pendiente de aprobación',
        '/admin'
    )

@en_segundo_plano
def _notificar_reserva_aprobada(reserva):
    """
    Envía un correo al cliente y al responsable cuando el admin aprueba
    una reserva de máquina.
    """
    destinatarios = set()
    if reserva.cliente.email:
        destinatarios.add(reserva.cliente.email)
    if reserva.responsable and reserva.responsable.email:
        destinatarios.add(reserva.responsable.email)

    if not destinatarios:
        return

    destinatarios = list(destinatarios)
    nombre_responsable = reserva.responsable.nombre if reserva.responsable else 'Sin especificar'
    fecha_inicio_fmt = reserva.fecha_inicio.strftime('%d/%m/%Y')
    fecha_fin_fmt = reserva.fecha_fin.strftime('%d/%m/%Y')

    if reserva.modalidad_entrega == 'DESPACHO':
        modalidad_label = f'Despacho — {reserva.direccion_entrega}' if reserva.direccion_entrega else 'Despacho'
    else:
        modalidad_label = 'Retiro en local'

    texto_plano = (
        f'Hola,\n\n'
        f'Tu solicitud de arriendo de {reserva.maquina.nombre} fue APROBADA.\n\n'
        f'Desde: {fecha_inicio_fmt}\n'
        f'Hasta: {fecha_fin_fmt}\n'
        f'Solicitado por: {nombre_responsable}\n'
        f'Modalidad: {modalidad_label}\n\n'
        f'Revisa el detalle en https://app.araratchile.com\n\n'
        f'Ararat Estructuras Metálicas'
    )

    celda_borde = 'padding:8px 12px; border:1px solid #d1d5db; text-align:left;'

    html = f'''
    <html>
    <body style="margin:0; padding:0; background-color:#f3f4f6; font-family: Arial, Helvetica, sans-serif;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color:#f3f4f6; padding:24px 0;">
        <tr>
          <td align="center">
            <table role="presentation" width="480" cellpadding="0" cellspacing="0" style="background-color:#ffffff; border-radius:8px; overflow:hidden; box-shadow:0 1px 3px rgba(0,0,0,0.1);">
              <tr>
                <td style="background-color:#0f0f0f; padding:18px 24px;">
                  <table role="presentation" cellpadding="0" cellspacing="0">
                    <tr>
                      <td style="vertical-align:middle; padding-right:12px;">
                        <img src="{LOGO_URL}" alt="Ararat" height="48" style="display:block; height:48px; width:auto;">
                      </td>
                      <td style="vertical-align:middle;">
                        <span style="color:#ffffff; font-size:16px; font-weight:bold;">ARRIENDO APROBADO</span>
                      </td>
                    </tr>
                  </table>
                </td>
              </tr>
              <tr>
                <td style="background-color:#22c55e; height:4px; font-size:0; line-height:0;">&nbsp;</td>
              </tr>
              <tr>
                <td style="padding:24px;">
                  <p style="margin:0 0 16px 0; font-size:15px; color:#111827;">
                    Tu solicitud de arriendo de <strong>{reserva.maquina.nombre}</strong> fue <strong>aprobada</strong>.
                  </p>
                  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse; margin:0 0 16px 0;">
                    <tr><td style="{celda_borde} font-weight:bold; width:40%;">Desde</td><td style="{celda_borde}">{fecha_inicio_fmt}</td></tr>
                    <tr><td style="{celda_borde} font-weight:bold;">Hasta</td><td style="{celda_borde}">{fecha_fin_fmt}</td></tr>
                    <tr><td style="{celda_borde} font-weight:bold;">Solicitado por</td><td style="{celda_borde}">{nombre_responsable}</td></tr>
                    <tr><td style="{celda_borde} font-weight:bold;">Modalidad</td><td style="{celda_borde}">{modalidad_label}</td></tr>
                  </table>
                </td>
              </tr>
              <tr>
                <td style="background-color:#f9fafb; padding:16px 24px; border-top:1px solid #e5e7eb;">
                  <p style="margin:0; font-size:12px; color:#9ca3af;">
                    Ararat Estructuras Metálicas SPA &middot; La Rinconada de Huelquén Sitio 4 Lote B, Paine<br>
                    Este es un correo automático, no es necesario responderlo.
                  </p>
                </td>
              </tr>
            </table>
          </td>
        </tr>
      </table>
    </body>
    </html>
    '''

    try:
        email = EmailMultiAlternatives(
            subject=f'Arriendo aprobado — {reserva.maquina.nombre}',
            body=texto_plano,
            from_email=None,
            to=destinatarios,
        )
        email.attach_alternative(html, 'text/html')
        email.send(fail_silently=True)
    except Exception:
        pass

    enviar_push(
        reserva.cliente,
        'Arriendo aprobado',
        f'{reserva.maquina.nombre} — tu reserva fue aprobada.',
        '/cliente'
    )

def _enviar_correo_pedido(pedido, destinatarios, asunto, mostrar_precio, reply_to):
    """
    Arma y envía el correo de un pedido de ferretería/repuestos.
    Si mostrar_precio=True, la tabla incluye SKU y Precio; si es False,
    solo Producto, SKU y Cantidad (sin precio) — pensado para el vendedor.

    El correo sale con from_email=None (usa DEFAULT_FROM_EMAIL, la cuenta
    real autenticada en el servidor SMTP), para no ser rechazado/filtrado
    por SPF/DKIM. El parámetro reply_to hace que, si el destinatario aprieta
    "Responder", le llegue a la persona/cuenta que corresponde.
    """
    empresa = pedido.cliente.empresa
    categoria = pedido.get_categoria_display()
    nombre_responsable = pedido.responsable.nombre if pedido.responsable else 'Sin especificar'
    items = pedido.items.all()

    if mostrar_precio:
        filas_texto = '\n'.join(
            f"- {item.nombre} (SKU: {item.sku or '-'}) x{item.cantidad} "
            f"— ${item.precio or 0:,.0f}".replace(',', '.')
            for item in items
        )
        total = sum((item.precio or 0) * item.cantidad for item in items)
    else:
        filas_texto = '\n'.join(
            f"- {item.nombre} (SKU: {item.sku or '-'}) x{item.cantidad}"
            for item in items
        )
        total = None

    texto_plano = (
        f'Nueva solicitud de {categoria}.\n\n'
        f'Empresa: {empresa.nombre if empresa else "-"}\n'
        f'Solicitado por: {nombre_responsable}\n'
        f'Centro de costo: {pedido.centro_costo}\n\n'
        f'Ítems pedidos:\n{filas_texto}\n\n'
        + (f'Total: ${total:,.0f}'.replace(',', '.') + '\n\n' if total is not None else '')
        + f'Revisa el detalle en el sistema: https://app.araratchile.com'
    )

    celda_borde = 'padding:8px 12px; border:1px solid #d1d5db; text-align:center;'
    encabezado_borde = 'padding:8px 12px; border:1px solid #d1d5db; text-align:center; background-color:#111827; color:#ffffff; font-size:12px; font-weight:bold;'

    if mostrar_precio:
        filas_html = ''.join(
            f'<tr>'
            f'<td style="{celda_borde}">{item.nombre}</td>'
            f'<td style="{celda_borde}">{item.cantidad}</td>'
            f'<td style="{celda_borde}">{item.sku or "-"}</td>'
            f'<td style="{celda_borde}">${(item.precio or 0):,.0f}</td>'
            f'</tr>'.replace(',', '.')
            for item in items
        )
        encabezados_html = (
            f'<td style="{encabezado_borde}">Producto</td>'
            f'<td style="{encabezado_borde}">Cantidad</td>'
            f'<td style="{encabezado_borde}">SKU</td>'
            f'<td style="{encabezado_borde}">Precio</td>'
        )
        fila_total_html = (
            f'<tr><td colspan="3" style="{celda_borde} font-weight:bold;">Total + IVA</td>'
            f'<td style="{celda_borde} font-weight:bold;">${total:,.0f}</td></tr>'.replace(',', '.')
        )
    else:
        filas_html = ''.join(
            f'<tr>'
            f'<td style="{celda_borde}">{item.nombre}</td>'
            f'<td style="{celda_borde}">{item.cantidad}</td>'
            f'<td style="{celda_borde}">{item.sku or "-"}</td>'
            f'</tr>'
            for item in items
        )
        encabezados_html = (
            f'<td style="{encabezado_borde}">Producto</td>'
            f'<td style="{encabezado_borde}">Cantidad</td>'
            f'<td style="{encabezado_borde}">SKU</td>'
        )
        fila_total_html = ''

    html = f'''
    <html>
    <body style="margin:0; padding:0; background-color:#f3f4f6; font-family: Arial, Helvetica, sans-serif;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color:#f3f4f6; padding:24px 0;">
        <tr>
          <td align="center">
            <table role="presentation" width="480" cellpadding="0" cellspacing="0" style="background-color:#ffffff; border-radius:8px; overflow:hidden; box-shadow:0 1px 3px rgba(0,0,0,0.1);">
              <tr>
                <td style="background-color:#0f0f0f; padding:18px 24px;">
                  <span style="color:#ffffff; font-size:16px; font-weight:bold;">Solicitud De Cotizacion Ararat</span>
                </td>
              </tr>
              <tr>
                <td style="background-color:#be1e1e; height:4px; font-size:0; line-height:0;">&nbsp;</td>
              </tr>
              <tr>
                <td style="padding:24px;">
                  <p style="margin:0 0 4px 0; font-size:14px; color:#111827;">Estimados,</p>
                  <p style="margin:0 0 16px 0; font-size:14px; color:#111827;">Junto con saludar, les solicitamos por favor generar a la brevedad una cotización para los siguientes productos, considerando precio mayorista:</p>
                  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse; margin:0 0 16px 0; width:100%;">
                    <tr>{encabezados_html}</tr>
                    {filas_html}
                    {fila_total_html}
                  </table>
                </td>
              </tr>
            </table>
          </td>
        </tr>
      </table>
    </body>
    </html>
    '''

    email = EmailMultiAlternatives(
        subject=asunto,
        body=texto_plano,
        from_email=None,
        to=destinatarios,
        reply_to=[reply_to],
    )
    email.attach_alternative(html, 'text/html')
    email.send(fail_silently=False)


@en_segundo_plano
def _notificar_pedido_ferreteria(pedido):
    """
    Envía la(s) notificación(es) de un pedido nuevo. El remitente técnico
    (From) siempre es la cuenta real autenticada (DEFAULT_FROM_EMAIL) para
    pasar SPF/DKIM; el "Responder a" queda con la cuenta correspondiente:

    - Ferretería Industrial (INSUMOS): DOS correos, ambos con
      reply_to=notificaciones@araratchile.com:
        1) a ventasapp@araratchile.com, con producto/sku/cantidad/precio + total
        2) a fdonoso@aco.cl (vendedor), con producto/sku/cantidad, sin precio
    - Repuestos industriales (REPUESTOS): un solo correo, reply_to=notificaciones@araratchile.com,
      a ventasrepuestos@araratchile.com, con la tabla completa.
    """
    categoria_label = pedido.get_categoria_display()
    empresa = pedido.cliente.empresa
    nombre_empresa = empresa.nombre if empresa else ''

    if pedido.categoria == PedidoFerreteria.Categoria.INSUMOS:
        asunto_jefe = f'{categoria_label} — {nombre_empresa}'
        asunto_vendedor = f'Solicitud de cotización'

        _enviar_correo_pedido(
            pedido, [FERRETERIA_INSUMOS_JEFE_EMAIL], asunto_jefe,
            mostrar_precio=True, reply_to=FERRETERIA_INSUMOS_FROM_EMAIL
        )
        _enviar_correo_pedido(
            pedido, [FERRETERIA_INSUMOS_VENDEDOR_EMAIL], asunto_vendedor,
            mostrar_precio=False, reply_to=FERRETERIA_INSUMOS_FROM_EMAIL
        )
    else:
        asunto = f'Nueva solicitud de {categoria_label} — {nombre_empresa}'
        _enviar_correo_pedido(
            pedido, [REPUESTOS_JEFE_EMAIL], asunto,
            mostrar_precio=True, reply_to=REPUESTOS_FROM_EMAIL
        )

    # Estos destinatarios (jefe/vendedor de ferretería) son emails externos,
    # no Usuarios del sistema, así que no reciben push - solo email.
    # Sí avisamos a los admins internos, igual que con las demás solicitudes.
    _notificar_admins_push(
        f'Nuevo pedido de {categoria_label}',
        f'{nombre_empresa} — revisar en el sistema',
        '/admin'
    )


class EmpresaViewSet(RegistraEliminacionMixin, viewsets.ModelViewSet):
    queryset = Empresa.objects.prefetch_related('responsables')
    serializer_class = EmpresaSerializer
    permission_classes = [permissions.IsAuthenticated]
    historial_tipo = 'Empresa'

    def historial_descripcion(self, instance):
        return instance.nombre
    
    def get_permissions(self):
        if self.action in ['create', 'update', 'partial_update', 'destroy']:
            return [EsAdmin()]
        return [permissions.IsAuthenticated()]


class ResponsableViewSet(RegistraEliminacionMixin, viewsets.ModelViewSet):
    serializer_class = ResponsableSerializer
    permission_classes = [permissions.IsAuthenticated]
    historial_tipo = 'Responsable'

    def historial_descripcion(self, instance):
        return f"{instance.nombre} ({instance.empresa.nombre})"

    def get_queryset(self):
        user = self.request.user
        if user.rol == 'ADMIN':
            qs = Responsable.objects.all()
            empresa_id = self.request.query_params.get('empresa')
            if empresa_id:
                qs = qs.filter(empresa_id=empresa_id)
            return qs
        elif user.rol == 'CLIENTE' and user.empresa:
            # En orden de creación: el primero es el que comenta por defecto.
            return Responsable.objects.filter(empresa=user.empresa).order_by('id')
        return Responsable.objects.none()

    def get_permissions(self):
        if self.action in ['create', 'update', 'partial_update', 'destroy']:
            return [EsAdmin()]
        return [permissions.IsAuthenticated()]


class UsuarioViewSet(RegistraEliminacionMixin, viewsets.ModelViewSet):
    queryset = Usuario.objects.select_related('empresa')
    permission_classes = [EsAdmin]
    historial_tipo = 'Usuario'

    def historial_descripcion(self, instance):
        nombre = f"{instance.first_name} {instance.last_name}".strip()
        empresa = f" — {instance.empresa.nombre}" if instance.empresa else ''
        return f"{instance.username} ({nombre or instance.get_rol_display()}){empresa}"

    def get_serializer_class(self):
        if self.action in ['create', 'update', 'partial_update']:
            return UsuarioCreateSerializer
        return UsuarioSerializer

    @action(detail=False, methods=['get'], permission_classes=[permissions.IsAuthenticated])
    def me(self, request):
        serializer = UsuarioSerializer(request.user)
        return Response(serializer.data)


@en_segundo_plano
def _notificar_nuevo_trabajo(trabajo):
    """
    Envía un correo a todos los admins con email cargado cuando un cliente
    crea un trabajo de Maestranza de cualquier categoría, para que se
    enteren de la solicitud sin tener que estar mirando el panel.
    """
    destinatarios = list(
        Usuario.objects.filter(rol='ADMIN').exclude(email='').values_list('email', flat=True)
    )
    if not destinatarios:
        return

    empresa = trabajo.cliente.empresa if trabajo.cliente else None
    nombre_empresa = empresa.nombre if empresa else (trabajo.cliente.username if trabajo.cliente else '-')
    nombre_responsable = trabajo.responsable.nombre if trabajo.responsable else 'Sin especificar'
    categoria_label = trabajo.get_categoria_display()

    texto_plano = (
        f'Nueva solicitud de {categoria_label}.\n\n'
        f'Empresa: {nombre_empresa}\n'
        f'Solicitado por: {nombre_responsable}\n'
        f'Centro de costo: {trabajo.centro_costo}\n\n'
        f'Descripción:\n{trabajo.descripcion}\n\n'
        f'Revísalo en https://app.araratchile.com\n\n'
        f'Ararat Estructuras Metálicas'
    )

    celda_borde = 'padding:8px 12px; border:1px solid #d1d5db; text-align:left;'
    html = f'''
    <html>
    <body style="margin:0; padding:0; background-color:#f3f4f6; font-family: Arial, Helvetica, sans-serif;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color:#f3f4f6; padding:24px 0;">
        <tr>
          <td align="center">
            <table role="presentation" width="480" cellpadding="0" cellspacing="0" style="background-color:#ffffff; border-radius:8px; overflow:hidden; box-shadow:0 1px 3px rgba(0,0,0,0.1);">
              <tr>
                <td style="background-color:#0f0f0f; padding:18px 24px;">
                  <table role="presentation" cellpadding="0" cellspacing="0">
                    <tr>
                      <td style="vertical-align:middle; padding-right:12px;">
                        <img src="{LOGO_URL}" alt="Ararat" height="48" style="display:block; height:48px; width:auto;">
                      </td>
                      <td style="vertical-align:middle;">
                        <span style="color:#ffffff; font-size:16px; font-weight:bold;">NUEVA SOLICITUD — {categoria_label.upper()}</span>
                      </td>
                    </tr>
                  </table>
                </td>
              </tr>
              <tr>
                <td style="background-color:#be1e1e; height:4px; font-size:0; line-height:0;">&nbsp;</td>
              </tr>
              <tr>
                <td style="padding:24px;">
                  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse; margin:0 0 16px 0;">
                    <tr><td style="{celda_borde} font-weight:bold; width:40%;">Empresa</td><td style="{celda_borde}">{nombre_empresa}</td></tr>
                    <tr><td style="{celda_borde} font-weight:bold;">Solicitado por</td><td style="{celda_borde}">{nombre_responsable}</td></tr>
                    <tr><td style="{celda_borde} font-weight:bold;">Centro de costo</td><td style="{celda_borde}">{trabajo.centro_costo}</td></tr>
                  </table>
                  <p style="margin:0; font-size:14px; color:#111827; white-space:pre-line;">{trabajo.descripcion}</p>
                </td>
              </tr>
              <tr>
                <td style="background-color:#f9fafb; padding:16px 24px; border-top:1px solid #e5e7eb;">
                  <p style="margin:0; font-size:12px; color:#9ca3af;">
                    Ararat Estructuras Metálicas SPA &middot; La Rinconada de Huelquén Sitio 4 Lote B, Paine<br>
                    Este es un correo automático, no es necesario responderlo.
                  </p>
                </td>
              </tr>
            </table>
          </td>
        </tr>
      </table>
    </body>
    </html>
    '''

    try:
        email = EmailMultiAlternatives(
            subject=f'Nueva solicitud de {categoria_label} — {nombre_empresa}',
            body=texto_plano,
            from_email=None,
            to=destinatarios,
        )
        email.attach_alternative(html, 'text/html')
        email.send(fail_silently=True)
    except Exception:
        pass

    _notificar_admins_push(
        f'Nueva solicitud de {categoria_label}',
        f'{nombre_empresa} — {nombre_responsable}',
        '/admin'
    )


@en_segundo_plano
def _notificar_trabajo_aprobado(trabajo):
    """
    Envía un correo al cliente y al responsable del trabajo cuando el admin
    lo aprueba, avisando que el trabajo quedó en proceso.
    """
    destinatarios = set()
    if trabajo.cliente and trabajo.cliente.email:
        destinatarios.add(trabajo.cliente.email)
    if trabajo.responsable and trabajo.responsable.email:
        destinatarios.add(trabajo.responsable.email)
    if not destinatarios:
        return
    destinatarios = list(destinatarios)

    empresa = trabajo.cliente.empresa if trabajo.cliente else None
    nombre_empresa = empresa.nombre if empresa else 'tu empresa'
    categoria_label = trabajo.get_categoria_display()

    texto_plano = (
        f'Hola,\n\n'
        f'Tu solicitud de {categoria_label} (#{trabajo.correlativo}) fue aprobada '
        f'y ya está en proceso.\n\n'
        f'Descripción: {trabajo.descripcion}\n\n'
        f'Puedes revisar el avance en https://app.araratchile.com\n\n'
        f'Ararat Estructuras Metálicas'
    )

    celda_borde = 'padding:8px 12px; border:1px solid #d1d5db; text-align:left;'
    html = f'''
    <html>
    <body style="margin:0; padding:0; background-color:#f3f4f6; font-family: Arial, Helvetica, sans-serif;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color:#f3f4f6; padding:24px 0;">
        <tr>
          <td align="center">
            <table role="presentation" width="480" cellpadding="0" cellspacing="0" style="background-color:#ffffff; border-radius:8px; overflow:hidden; box-shadow:0 1px 3px rgba(0,0,0,0.1);">
              <tr>
                <td style="background-color:#0f0f0f; padding:18px 24px;">
                  <table role="presentation" cellpadding="0" cellspacing="0">
                    <tr>
                      <td style="vertical-align:middle; padding-right:12px;">
                        <img src="{LOGO_URL}" alt="Ararat" height="48" style="display:block; height:48px; width:auto;">
                      </td>
                      <td style="vertical-align:middle;">
                        <span style="color:#ffffff; font-size:16px; font-weight:bold;">TRABAJO EN PROCESO</span>
                      </td>
                    </tr>
                  </table>
                </td>
              </tr>
              <tr>
                <td style="background-color:#be1e1e; height:4px; font-size:0; line-height:0;">&nbsp;</td>
              </tr>
              <tr>
                <td style="padding:24px;">
                  <p style="margin:0 0 16px 0; font-size:15px; color:#111827;">
                    Se aprobó tu solicitud de <strong>{categoria_label}</strong> y ya está en proceso.
                  </p>
                  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse; margin:0 0 16px 0;">
                    <tr><td style="{celda_borde} font-weight:bold; width:40%;">Empresa</td><td style="{celda_borde}">{nombre_empresa}</td></tr>
                    <tr><td style="{celda_borde} font-weight:bold;">Trabajo</td><td style="{celda_borde}">#{trabajo.correlativo}</td></tr>
                  </table>
                  <p style="margin:0; font-size:14px; color:#111827;">{trabajo.descripcion}</p>
                </td>
              </tr>
              <tr>
                <td style="background-color:#f9fafb; padding:16px 24px; border-top:1px solid #e5e7eb;">
                  <p style="margin:0; font-size:12px; color:#9ca3af;">
                    Ararat Estructuras Metálicas SPA &middot; La Rinconada de Huelquén Sitio 4 Lote B, Paine<br>
                    Este es un correo automático, no es necesario responderlo.
                  </p>
                </td>
              </tr>
            </table>
          </td>
        </tr>
      </table>
    </body>
    </html>
    '''

    try:
        email = EmailMultiAlternatives(
            subject=f'Trabajo #{trabajo.correlativo} en proceso — Ararat',
            body=texto_plano,
            from_email=None,
            to=destinatarios,
        )
        email.attach_alternative(html, 'text/html')
        email.send(fail_silently=True)
    except Exception:
        pass

    if trabajo.cliente:
        enviar_push(
            trabajo.cliente,
            f'Trabajo #{trabajo.correlativo} en proceso',
            'Tu solicitud fue aprobada y ya está en curso.',
            '/cliente'
        )


@en_segundo_plano
def _notificar_comentario_admin(trabajo, comentario):
    """
    Correo a los admins cuando el CLIENTE agrega un comentario a un trabajo
    (no se notifica cuando el que comenta es el propio admin).
    """
    destinatarios = list(
        Usuario.objects.filter(rol='ADMIN').exclude(email='').values_list('email', flat=True)
    )
    if not destinatarios:
        return

    empresa = trabajo.cliente.empresa if trabajo.cliente else None
    nombre_empresa = empresa.nombre if empresa else '-'
    autor = comentario.responsable.nombre if comentario.responsable else trabajo.cliente.username

    texto_plano = (
        f'{autor} ({nombre_empresa}) comentó en el trabajo #{trabajo.correlativo} '
        f'({trabajo.get_categoria_display()}):\n\n'
        f'"{comentario.mensaje}"\n\n'
        f'Revísalo en https://app.araratchile.com\n\n'
        f'Ararat Estructuras Metálicas'
    )

    try:
        email = EmailMultiAlternatives(
            subject=f'Nuevo comentario — Trabajo #{trabajo.correlativo}',
            body=texto_plano,
            from_email=None,
            to=destinatarios,
        )
        email.send(fail_silently=True)
    except Exception:
        pass

    _notificar_admins_push(
        f'Nuevo comentario — Trabajo #{trabajo.correlativo}',
        f'{autor} ({nombre_empresa}): {comentario.mensaje[:80]}',
        '/admin'
    )


@en_segundo_plano
def _notificar_bitacora_admin(trabajo, entrada):
    """Correo + push a los admins cuando el CLIENTE agrega algo a la bitácora de un proyecto."""
    empresa = trabajo.cliente.empresa if trabajo.cliente else None
    nombre_empresa = empresa.nombre if empresa else '-'
    autor = entrada.responsable.nombre if entrada.responsable else trabajo.cliente.username
    cantidad = entrada.archivos.count()
    adjuntos = f' (+{cantidad} archivo(s))' if cantidad else ''
    resumen = entrada.texto or 'Subió archivos a la bitácora'

    destinatarios = list(
        Usuario.objects.filter(rol='ADMIN').exclude(email='').values_list('email', flat=True)
    )
    if destinatarios:
        texto_plano = (
            f'{autor} ({nombre_empresa}) agregó a la bitácora del proyecto #{trabajo.correlativo}{adjuntos}:\n\n'
            f'"{resumen}"\n\n'
            f'Revísalo en https://app.araratchile.com\n\n'
            f'Ararat Estructuras Metálicas'
        )
        try:
            EmailMultiAlternatives(
                subject=f'Novedad en el proyecto #{trabajo.correlativo}',
                body=texto_plano,
                from_email=None,
                to=destinatarios,
            ).send(fail_silently=True)
        except Exception:
            pass

    _notificar_admins_push(
        f'Bitácora — Proyecto #{trabajo.correlativo}',
        f'{autor} ({nombre_empresa}): {resumen[:80]}{adjuntos}',
        '/admin'
    )


@en_segundo_plano
def _drive_a_papelera(drive_ids):
    """Manda a la papelera de Drive los archivos de una entrada borrada (recuperables 30 días)."""
    for drive_id in drive_ids:
        try:
            google_drive.enviar_a_papelera(drive_id)
        except google_drive.DriveError as e:
            logger.warning('No se pudo mandar a la papelera de Drive %s: %s', drive_id, e)


@en_segundo_plano
def _notificar_completado_admin(trabajo):
    """Correo a los admins cuando un trabajo se marca como Terminado."""
    destinatarios = list(
        Usuario.objects.filter(rol='ADMIN').exclude(email='').values_list('email', flat=True)
    )
    if not destinatarios:
        return

    empresa = trabajo.cliente.empresa if trabajo.cliente else None
    nombre_empresa = empresa.nombre if empresa else '-'

    texto_plano = (
        f'El trabajo #{trabajo.correlativo} ({trabajo.get_categoria_display()}) de '
        f'{nombre_empresa} se marcó como Terminado. Ya se notificó al cliente para '
        f'que elija retiro o despacho.\n\n'
        f'Ararat Estructuras Metálicas'
    )

    try:
        email = EmailMultiAlternatives(
            subject=f'Trabajo #{trabajo.correlativo} completado — {nombre_empresa}',
            body=texto_plano,
            from_email=None,
            to=destinatarios,
        )
        email.send(fail_silently=True)
    except Exception:
        pass

    _notificar_admins_push(
        f'Trabajo #{trabajo.correlativo} completado',
        f'{nombre_empresa} — ya se notificó al cliente',
        '/admin'
    )


@en_segundo_plano
def _notificar_modalidad_admin(trabajo):
    """Correo a los admins cuando el cliente elige retiro/despacho."""
    destinatarios = list(
        Usuario.objects.filter(rol='ADMIN').exclude(email='').values_list('email', flat=True)
    )
    if not destinatarios:
        return

    empresa = trabajo.cliente.empresa if trabajo.cliente else None
    nombre_empresa = empresa.nombre if empresa else '-'
    modalidad_label = (
        f'Despacho — {trabajo.direccion_entrega}' if trabajo.modalidad_entrega == 'DESPACHO'
        else 'Retiro en local'
    )

    texto_plano = (
        f'{nombre_empresa} eligió cómo recibir el trabajo #{trabajo.correlativo} '
        f'({trabajo.get_categoria_display()}):\n\n'
        f'{modalidad_label}\n\n'
        f'Ararat Estructuras Metálicas'
    )

    try:
        email = EmailMultiAlternatives(
            subject=f'Modalidad de entrega elegida — Trabajo #{trabajo.correlativo}',
            body=texto_plano,
            from_email=None,
            to=destinatarios,
        )
        email.send(fail_silently=True)
    except Exception:
        pass

    _notificar_admins_push(
        f'Modalidad elegida — Trabajo #{trabajo.correlativo}',
        f'{nombre_empresa}: {modalidad_label}',
        '/admin'
    )


class TrabajoMaestranzaViewSet(PapeleraMixin, viewsets.ModelViewSet):
    serializer_class = TrabajoMaestranzaSerializer
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    historial_tipo = 'Trabajo de Maestranza'  # = TIPO_HISTORIAL_TRABAJO

    def historial_descripcion(self, instance):
        empresa = instance.cliente.empresa.nombre if instance.cliente and instance.cliente.empresa else '-'
        return f"#{instance.correlativo} {instance.get_categoria_display()} - {empresa}"

    def _url_absoluta(self, imagefield):
        try:
            url = imagefield.url
        except ValueError:
            return None
        request = getattr(self, 'request', None)
        return request.build_absolute_uri(url) if request else url

    def historial_detalle(self, instance):
        fotos = []
        if instance.foto:
            url = self._url_absoluta(instance.foto)
            if url:
                fotos.append(url)
        for foto in instance.fotos.all():
            if foto.imagen:
                url = self._url_absoluta(foto.imagen)
                if url:
                    fotos.append(url)

        empresa = instance.cliente.empresa if instance.cliente else None
        return {
            'orden_trabajo': f"#{instance.correlativo} {instance.get_categoria_display()}",
            'descripcion_trabajo': instance.descripcion,
            'centro_costo': instance.centro_costo,
            'responsable': instance.responsable.nombre if instance.responsable else None,
            'fotos': fotos,
            # Datos para poder reconstruir el trabajo desde el historial
            # (no se muestran en pantalla).
            'datos': {
                'correlativo': instance.correlativo,
                'categoria': instance.categoria,
                'cliente_id': instance.cliente_id,
                'empresa_id': empresa.id if empresa else None,
                'responsable_id': instance.responsable_id,
                'estado': instance.estado,
                'avance': instance.avance,
                'aprobado': instance.aprobado,
                'materiales': [
                    {'nombre': m.nombre, 'cantidad': m.cantidad}
                    for m in instance.materiales.all()
                ],
                # Al borrar el trabajo sus cotizaciones quedan sin trabajo;
                # al recuperarlo desde el historial se vuelven a vincular.
                'cotizaciones': list(instance.cotizaciones.values_list('id', flat=True)),
            },
        }


    def get_queryset(self):
        user = self.request.user
        if self.en_papelera():
            return self.get_queryset_papelera().select_related(
                'cliente__empresa', 'responsable', 'asignado_a'
            ).prefetch_related(
                'fotos', 'materiales', 'cotizaciones',
                models.Prefetch(
                    'comentarios',
                    queryset=ComentarioTrabajo.objects.select_related('autor', 'responsable'),
                ),
            )

        qs = TrabajoMaestranza.objects.select_related(
            'cliente__empresa', 'responsable', 'asignado_a',
            'detalle_flexible__manguera', 'detalle_flexible__terminal_entrada',
            'detalle_flexible__terminal_salida', 'detalle_flexible__ferula',
            'detalle_flexible__prensado',
        )
        # El prefetch solo al leer: las acciones que agregan fotos/materiales/
        # comentarios y luego devuelven el trabajo verían el caché sin lo nuevo.
        if self.action in ('list', 'retrieve'):
            qs = qs.prefetch_related(
                'materiales', 'fotos', 'cotizaciones', 'etapas',
                models.Prefetch(
                    'comentarios',
                    queryset=ComentarioTrabajo.objects.select_related('autor', 'responsable'),
                ),
            ).annotate(
                # Subconsulta (no Count con JOIN) para no agrupar toda la fila del trabajo.
                bitacora_sin_ver_anotado=Coalesce(
                    models.Subquery(
                        EntradaBitacora.objects.filter(trabajo=models.OuterRef('pk'), visto_admin=False)
                        .order_by().values('trabajo').annotate(c=models.Count('id')).values('c')[:1]
                    ),
                    0,
                ),
            )
        if user.rol == 'ADMIN':
            empresa_id = self.request.query_params.get('empresa')
            if empresa_id:
                qs = qs.filter(cliente__empresa_id=empresa_id)
            return qs.order_by('-created_at')
        elif user.rol == 'TRABAJADOR':
            return qs.filter(asignado_a=user).order_by('-created_at')
        return qs.filter(cliente=user).order_by('-created_at')

    def get_permissions(self):
        if self.action in ['update', 'partial_update', 'destroy', *self.ACCIONES_PAPELERA]:
            return [EsAdmin()]
        # super() respeta el permission_classes de cada @action (ej. EsAdmin).
        return super().get_permissions()

    # "Eliminar trabajo" lo manda a la papelera (PapeleraMixin): se restaura
    # tal cual (fotos, materiales, comentarios, ficha de flexibles y
    # cotizaciones) o se elimina definitivamente.

    def perform_create(self, serializer):
        cliente = self.request.user
        if self.request.user.rol == 'ADMIN':
            cliente_id = self.request.data.get('cliente')
            if cliente_id:
                cliente_elegido = Usuario.objects.filter(pk=cliente_id, rol='CLIENTE').first()
                if cliente_elegido:
                    cliente = cliente_elegido
        trabajo = serializer.save(cliente=cliente)
        for foto in self.request.FILES.getlist('fotos'):
            FotoTrabajo.objects.create(trabajo=trabajo, imagen=foto)
        _notificar_nuevo_trabajo(trabajo)

    def perform_update(self, serializer):
        estaba_aprobado = serializer.instance.aprobado
        asignado_anterior_id = serializer.instance.asignado_a_id
        trabajo = serializer.save()
        if trabajo.aprobado and not estaba_aprobado:
            _notificar_trabajo_aprobado(trabajo)
        # Aviso push al Trabajador cuando se le asigna (o reasigna) el trabajo.
        # No hay email para esto hoy, así que el push es el único aviso instantáneo.
        if trabajo.asignado_a_id and trabajo.asignado_a_id != asignado_anterior_id:
            enviar_push(
                trabajo.asignado_a,
                'Nuevo trabajo asignado',
                f'#{trabajo.correlativo} — {trabajo.descripcion[:60]}',
                '/trabajador'
            )

    def _puede_operar(self, request, trabajo):
        return request.user.rol == 'ADMIN' or trabajo.asignado_a_id == request.user.id

    @action(detail=True, methods=['patch'], permission_classes=[EsAdmin])
    def aprobar(self, request, pk=None):
        trabajo = self.get_object()
        trabajo.aprobado = True
        trabajo.save()
        _notificar_trabajo_aprobado(trabajo)
        return Response(TrabajoMaestranzaSerializer(trabajo).data)

    @action(detail=True, methods=['patch'], permission_classes=[permissions.IsAuthenticated])
    def actualizar_foto(self, request, pk=None):
        trabajo = self.get_object()
        es_admin = request.user.rol == 'ADMIN'
        if not es_admin and trabajo.cliente != request.user:
            return Response({'error': 'No autorizado'}, status=403)
        if not es_admin and trabajo.estado != 'PENDIENTE':
            return Response(
                {'error': 'Solo puedes agregar fotos mientras el trabajo está pendiente'},
                status=400,
            )
        fotos = request.FILES.getlist('fotos')
        if not fotos:
            return Response({'error': 'Falta la foto'}, status=400)
        for foto in fotos:
            FotoTrabajo.objects.create(trabajo=trabajo, imagen=foto)
        return Response(TrabajoMaestranzaSerializer(trabajo).data)

    @action(detail=True, methods=['delete'], url_path='fotos/(?P<foto_id>[^/.]+)', permission_classes=[permissions.IsAuthenticated])
    def eliminar_foto(self, request, pk=None, foto_id=None):
        trabajo = self.get_object()
        es_admin = request.user.rol == 'ADMIN'
        if not es_admin and trabajo.cliente != request.user:
            return Response({'error': 'No autorizado'}, status=403)
        if not es_admin and trabajo.estado != 'PENDIENTE':
            return Response(
                {'error': 'Solo puedes borrar fotos mientras el trabajo está pendiente'},
                status=400,
            )
        try:
            foto = trabajo.fotos.get(pk=foto_id)
        except FotoTrabajo.DoesNotExist:
            return Response({'error': 'Foto no encontrada'}, status=404)
        foto.delete()
        return Response(TrabajoMaestranzaSerializer(trabajo).data)

    @action(detail=True, methods=['patch'], permission_classes=[permissions.IsAuthenticated])
    def actualizar_progreso(self, request, pk=None):
        trabajo = self.get_object()
        if not self._puede_operar(request, trabajo):
            return Response({'error': 'No autorizado'}, status=403)

        if 'estado' in request.data:
            trabajo.estado = request.data['estado']
        if 'avance' in request.data:
            avance = request.data['avance']
            if avance in (None, ''):
                avance = 0
            try:
                avance = int(avance)
            except (TypeError, ValueError):
                return Response({'error': 'El avance debe ser un número entre 0 y 100.'}, status=400)
            if not (0 <= avance <= 100):
                return Response({'error': 'El avance debe estar entre 0 y 100.'}, status=400)
            trabajo.avance = avance
        if 'tiempo_entrega' in request.data:
            trabajo.tiempo_entrega = request.data['tiempo_entrega'] or None

        trabajo.save()
        return Response(TrabajoMaestranzaSerializer(trabajo).data)

    @action(detail=True, methods=['patch'])
    def marcar_completado(self, request, pk=None):
        trabajo = self.get_object()

        if hasattr(trabajo, 'detalle_flexible'):
            faltantes = trabajo.detalle_flexible.productos_faltantes()
            if faltantes:
                return Response(
                    {
                        'error': 'No se puede completar el trabajo: faltan productos en el catálogo de Flexibles.',
                        'productos_faltantes': faltantes,
                    },
                    status=400,
                )
        trabajo.estado = 'TERMINADO'
        trabajo.avance = 100
        if hasattr(trabajo, 'detalle_flexible'):
            trabajo.detalle_flexible.descontar_stock()

        trabajo.save()
        _notificar_responsables(trabajo)
        _notificar_completado_admin(trabajo)
        return Response(TrabajoMaestranzaSerializer(trabajo).data)

    @action(detail=True, methods=['patch'], permission_classes=[permissions.IsAuthenticated])
    def elegir_entrega(self, request, pk=None):
        trabajo = self.get_object()
        if trabajo.cliente != request.user:
            return Response({'error': 'No autorizado'}, status=403)
        if trabajo.estado != 'TERMINADO':
            return Response({'error': 'El trabajo todavía no está completado'}, status=400)

        modalidad = request.data.get('modalidad_entrega')
        direccion = request.data.get('direccion_entrega', '')
        if modalidad not in ['RETIRO', 'DESPACHO']:
            return Response({'error': 'Modalidad inválida'}, status=400)
        if modalidad == 'DESPACHO' and not direccion.strip():
            return Response({'error': 'Falta la dirección de entrega'}, status=400)

        trabajo.modalidad_entrega = modalidad
        trabajo.direccion_entrega = direccion if modalidad == 'DESPACHO' else ''
        trabajo.save()
        _notificar_modalidad_admin(trabajo)
        return Response(TrabajoMaestranzaSerializer(trabajo).data)

    @action(detail=True, methods=['patch'], permission_classes=[permissions.IsAuthenticated])
    def reportar_retraso(self, request, pk=None):
        trabajo = self.get_object()
        if not self._puede_operar(request, trabajo):
            return Response({'error': 'No autorizado'}, status=403)

        from django.utils import timezone
        motivo = request.data.get('motivo', '')
        trabajo.retrasado = True
        trabajo.motivo_retraso = motivo
        trabajo.fecha_retraso = timezone.now()
        trabajo.save()

        SolicitudMaterial.objects.create(trabajo=trabajo, descripcion=motivo)

        _notificar_admins_push(
            f'Retraso reportado — Trabajo #{trabajo.correlativo}',
            motivo[:100] if motivo else 'Sin motivo especificado',
            '/admin'
        )

        return Response(TrabajoMaestranzaSerializer(trabajo).data)

    @action(detail=True, methods=['post'], permission_classes=[permissions.IsAuthenticated])
    def agregar_material(self, request, pk=None):
        trabajo = self.get_object()
        if not self._puede_operar(request, trabajo):
            return Response({'error': 'No autorizado'}, status=403)
        serializer = MaterialUsadoSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(trabajo=trabajo)

        _notificar_admins_push(
            f'Material agregado — Trabajo #{trabajo.correlativo}',
            f"{request.data.get('nombre', '')} — {request.data.get('cantidad', '')}",
            '/admin'
        )

        return Response(TrabajoMaestranzaSerializer(trabajo).data)

    @action(detail=True, methods=['patch', 'delete'],url_path='materiales/(?P<material_id>[^/.]+)',permission_classes=[EsAdmin])
    def material_detalle(self, request, pk=None, material_id=None):
        trabajo = self.get_object()
        try:
            material = trabajo.materiales.get(pk=material_id)
        except MaterialUsado.DoesNotExist:
            return Response({'error': 'Material no encontrado'}, status=404)

        if request.method == 'DELETE':
            material.delete()
            return Response(TrabajoMaestranzaSerializer(trabajo).data)

        serializer = MaterialUsadoSerializer(material, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(TrabajoMaestranzaSerializer(trabajo).data)

    # Campos de la ficha que mueven stock (el precio_total no).
    CAMPOS_STOCK_FLEXIBLE = {
        'manguera', 'largo_metros', 'terminal_entrada', 'terminal_salida', 'ferula', 'cantidad_ferulas',
    }

    @action(detail=True, methods=['post'])
    def guardar_detalle_flexible(self, request, pk=None):
        trabajo = self.get_object()
        if not self._puede_operar(request, trabajo):
            return Response({'error': 'No autorizado'}, status=403)

        with transaction.atomic():
            detalle = FlexibleDetalle.objects.select_for_update().filter(trabajo=trabajo).first()

            # Si el trabajo ya se completó, el stock de la ficha anterior ya se
            # descontó: al corregirla se devuelve ese stock y se descuenta el nuevo.
            reajustar_stock = bool(
                detalle and detalle.stock_descontado
                and self.CAMPOS_STOCK_FLEXIBLE & set(request.data.keys())
            )

            if detalle:
                serializer = FlexibleDetalleSerializer(detalle, data=request.data, partial=True)
            else:
                serializer = FlexibleDetalleSerializer(data={**request.data, 'trabajo': trabajo.id})
            serializer.is_valid(raise_exception=True)

            if reajustar_stock:
                detalle.devolver_stock()
            guardado = serializer.save(trabajo=trabajo)

            if reajustar_stock:
                guardado = FlexibleDetalle.objects.get(pk=guardado.pk)
                faltantes = guardado.productos_faltantes()
                if faltantes:
                    transaction.set_rollback(True)
                    return Response(
                        {
                            'error': 'No se pudo corregir la ficha: falta stock en el catálogo de Flexibles.',
                            'productos_faltantes': faltantes,
                        },
                        status=400,
                    )
                guardado.descontar_stock()

        return Response(FlexibleDetalleSerializer(guardado).data)

    @action(detail=True, methods=['post'], permission_classes=[permissions.IsAuthenticated])
    def agregar_comentario(self, request, pk=None):
        """
        Chat/notas entre el cliente y el admin sobre un trabajo ya aprobado.
        get_queryset ya limita qué trabajos puede ver cada rol, así que si
        el cliente llega aquí es porque el trabajo es suyo.
        """
        trabajo = self.get_object()
        user = request.user

        if user.rol not in ['ADMIN', 'CLIENTE']:
            return Response({'error': 'No autorizado'}, status=403)

        if not trabajo.aprobado:
            return Response({'error': 'El trabajo todavía no ha sido aprobado'}, status=400)

        mensaje = (request.data.get('mensaje') or '').strip()
        if not mensaje:
            return Response({'error': 'Escribe un mensaje'}, status=400)

        responsable_obj = None
        if user.rol == 'CLIENTE':
            responsable_id = request.data.get('responsable')
            if not responsable_id:
                return Response({'error': 'Selecciona quién de tu empresa está comentando'}, status=400)
            try:
                responsable_obj = Responsable.objects.get(id=responsable_id, empresa=user.empresa)
            except Responsable.DoesNotExist:
                return Response({'error': 'Responsable inválido'}, status=400)

        comentario = ComentarioTrabajo.objects.create(
            trabajo=trabajo, autor=user, responsable=responsable_obj, mensaje=mensaje,
            visto_admin=(user.rol != 'CLIENTE'),
        )
        if user.rol == 'CLIENTE':
            _notificar_comentario_admin(trabajo, comentario)
        else:
            # Comentario del admin: avisamos al cliente por push (no había
            # ningún aviso instantáneo para este caso).
            if trabajo.cliente:
                enviar_push(
                    trabajo.cliente,
                    f'Nuevo comentario — Trabajo #{trabajo.correlativo}',
                    mensaje[:80],
                    '/cliente'
                )
        return Response(TrabajoMaestranzaSerializer(trabajo).data)

    @action(detail=True, methods=['patch'], permission_classes=[EsAdmin])
    def marcar_comentarios_vistos(self, request, pk=None):
        trabajo = self.get_object()
        trabajo.comentarios.filter(visto_admin=False).update(visto_admin=True)
        trabajo.bitacora.filter(visto_admin=False).update(visto_admin=True)
        return Response({'ok': True})

    # ------------------------------------------------------------------
    # Proyectos de Fabricación: bitácora (con archivos en Google Drive) y etapas
    # ------------------------------------------------------------------
    MAX_ARCHIVOS_POR_ENTRADA = 30

    def _error_proyecto(self, request, trabajo):
        """Respuesta de error si este trabajo/usuario no puede usar la bitácora; None si puede."""
        if trabajo.categoria != TrabajoMaestranza.Categoria.FABRICACION:
            return Response({'error': 'La bitácora es solo para proyectos de Fabricación.'}, status=400)
        if request.user.rol not in ('ADMIN', 'CLIENTE'):
            return Response({'error': 'No autorizado'}, status=403)
        return None

    @staticmethod
    def _respuesta_error_drive(error):
        if not google_drive.configurado():
            return Response(
                {'error': 'Google Drive todavía no está conectado. Avísale al administrador.'}, status=503
            )
        logger.warning('Error de Google Drive: %s', error)
        return Response(
            {'error': 'No se pudo conectar con Google Drive. Intenta de nuevo en un momento.'}, status=502
        )

    def _carpeta_drive(self, trabajo):
        """Carpeta de Drive del proyecto; la crea con el primer archivo."""
        if trabajo.drive_carpeta_id:
            return trabajo.drive_carpeta_id
        with transaction.atomic():
            # El bloqueo evita que dos subidas simultáneas creen dos carpetas.
            bloqueado = TrabajoMaestranza.todos.select_for_update().get(pk=trabajo.pk)
            if not bloqueado.drive_carpeta_id:
                empresa = trabajo.cliente.empresa.nombre if trabajo.cliente.empresa else trabajo.cliente.username
                descripcion = ' '.join(trabajo.descripcion.split())[:60]
                nombre = f"#{trabajo.correlativo} {empresa} - {descripcion}"
                carpeta_id = google_drive.crear_carpeta(nombre, google_drive.carpeta_raiz())
                TrabajoMaestranza.todos.filter(pk=trabajo.pk).update(drive_carpeta_id=carpeta_id)
                bloqueado.drive_carpeta_id = carpeta_id
        trabajo.drive_carpeta_id = bloqueado.drive_carpeta_id
        return trabajo.drive_carpeta_id

    @action(detail=True, methods=['get', 'post'], url_path='bitacora')
    def bitacora(self, request, pk=None):
        trabajo = self.get_object()
        error = self._error_proyecto(request, trabajo)
        if error:
            return error
        es_admin = request.user.rol == 'ADMIN'

        if request.method == 'GET':
            entradas = trabajo.bitacora.select_related(
                'autor', 'responsable', 'etapa'
            ).prefetch_related('archivos')
            if not es_admin:
                entradas = entradas.filter(interna=False)
            return Response({
                'entradas': EntradaBitacoraSerializer(entradas, many=True).data,
                'drive_configurado': google_drive.configurado(),
                # La carpeta es privada (cuenta de la empresa): el enlace solo para admin.
                'drive_carpeta_url': google_drive.url_carpeta(trabajo.drive_carpeta_id) if es_admin else None,
            })

        texto = (request.data.get('texto') or '').strip()
        drive_ids = request.data.get('archivos') or []
        if not isinstance(drive_ids, list) or not all(isinstance(i, str) and i for i in drive_ids):
            return Response({'error': 'Lista de archivos inválida'}, status=400)
        drive_ids = list(dict.fromkeys(drive_ids))  # sin repetidos, mismo orden
        if not texto and not drive_ids:
            return Response({'error': 'Escribe algo o adjunta al menos un archivo'}, status=400)
        if len(drive_ids) > self.MAX_ARCHIVOS_POR_ENTRADA:
            return Response(
                {'error': f'Máximo {self.MAX_ARCHIVOS_POR_ENTRADA} archivos por entrada'}, status=400
            )

        interna = es_admin and str(request.data.get('interna', '')).lower() in ('true', '1')

        etapa = None
        etapa_id = request.data.get('etapa')
        if etapa_id:
            etapa = trabajo.etapas.filter(pk=etapa_id).first()
            if not etapa:
                return Response({'error': 'Etapa inválida'}, status=400)

        responsable = None
        if not es_admin:
            responsable_id = request.data.get('responsable')
            if responsable_id:
                responsable = Responsable.objects.filter(
                    pk=responsable_id, empresa=request.user.empresa
                ).first()
                if not responsable:
                    return Response({'error': 'Responsable inválido'}, status=400)
            elif request.user.empresa and request.user.empresa.responsables.exists():
                return Response({'error': 'Elige quién de tu empresa está escribiendo'}, status=400)

        # Cada archivo ya fue subido directo a Drive por el navegador: se
        # verifica que esté en la carpeta de ESTE proyecto (para que nadie
        # adjunte archivos ajenos) y se comparte para poder verlo en la app.
        if drive_ids and ArchivoBitacora.objects.filter(drive_id__in=drive_ids).exists():
            return Response({'error': 'Uno de los archivos ya está en otra entrada'}, status=400)
        archivos = []
        try:
            for drive_id in drive_ids:
                info = google_drive.obtener_archivo(drive_id)
                if (not trabajo.drive_carpeta_id or info.get('trashed')
                        or trabajo.drive_carpeta_id not in (info.get('parents') or [])):
                    return Response({'error': 'Archivo no encontrado en la carpeta del proyecto'}, status=400)
                google_drive.compartir_con_enlace(drive_id)
                archivos.append(info)
        except google_drive.DriveError as e:
            return self._respuesta_error_drive(e)

        with transaction.atomic():
            entrada = EntradaBitacora.objects.create(
                trabajo=trabajo, autor=request.user, responsable=responsable, etapa=etapa,
                texto=texto, interna=interna, visto_admin=es_admin,
            )
            for info in archivos:
                mime_type = info.get('mimeType') or ''
                ArchivoBitacora.objects.create(
                    entrada=entrada,
                    drive_id=info['id'],
                    nombre=(info.get('name') or 'archivo')[:255],
                    mime_type=mime_type[:150],
                    tamano=int(info.get('size') or 0),
                    tipo=ArchivoBitacora.tipo_desde_mime(mime_type),
                )

        if not es_admin:
            _notificar_bitacora_admin(trabajo, entrada)
        elif not interna and trabajo.cliente:
            enviar_push(
                trabajo.cliente,
                f'Novedad en tu proyecto #{trabajo.correlativo}',
                texto[:80] if texto else f'Se agregaron {len(archivos)} archivo(s) a la bitácora',
                '/cliente',
            )

        entrada = EntradaBitacora.objects.select_related(
            'autor', 'responsable', 'etapa'
        ).prefetch_related('archivos').get(pk=entrada.pk)
        return Response(EntradaBitacoraSerializer(entrada).data, status=201)

    @action(detail=True, methods=['delete'], url_path=r'bitacora/(?P<entrada_id>\d+)')
    def eliminar_entrada_bitacora(self, request, pk=None, entrada_id=None):
        trabajo = self.get_object()
        error = self._error_proyecto(request, trabajo)
        if error:
            return error
        entrada = trabajo.bitacora.filter(pk=entrada_id).first()
        if not entrada:
            return Response({'error': 'Entrada no encontrada'}, status=404)
        if request.user.rol != 'ADMIN' and entrada.autor_id != request.user.id:
            return Response({'error': 'Solo puedes borrar lo que tú escribiste'}, status=403)
        drive_ids = list(entrada.archivos.values_list('drive_id', flat=True))
        entrada.delete()
        if drive_ids:
            _drive_a_papelera(drive_ids)
        return Response(status=204)

    @action(detail=True, methods=['post'])
    def drive_subida(self, request, pk=None):
        """
        Abre una sesión de subida a la carpeta de Drive del proyecto. Devuelve
        la URL a la que el navegador sube el archivo directo (PUT).
        """
        trabajo = self.get_object()
        error = self._error_proyecto(request, trabajo)
        if error:
            return error
        nombre = (request.data.get('nombre') or '').strip() or 'archivo'
        mime_type = (request.data.get('mime_type') or '').strip() or 'application/octet-stream'
        try:
            tamano = int(request.data.get('tamano') or 0)
        except (TypeError, ValueError):
            tamano = 0
        # Prefijo con fecha y quién lo subió: la carpeta de Drive queda ordenada y legible.
        prefijo = timezone.localtime().strftime('%Y-%m-%d_%H%M')
        quien = 'admin' if request.user.rol == 'ADMIN' else 'cliente'
        try:
            carpeta_id = self._carpeta_drive(trabajo)
            upload_url = google_drive.iniciar_subida(
                f'{prefijo}_{quien}_{nombre}', mime_type, tamano, carpeta_id,
                request.headers.get('Origin'),
            )
        except google_drive.DriveError as e:
            return self._respuesta_error_drive(e)
        return Response({'upload_url': upload_url})

    @staticmethod
    def _recalcular_avance(trabajo):
        """
        Con etapas, el avance del proyecto = (completadas + media por cada
        etapa en progreso) / total. Solo llega a 100% con todas completadas.
        """
        etapas = list(trabajo.etapas.all())
        if not etapas:
            return
        trabajo.avance = avance_por_etapas(etapas)
        hay_movimiento = any(e.estado != EtapaProyecto.Estado.PENDIENTE for e in etapas)
        if hay_movimiento and trabajo.estado == TrabajoMaestranza.Estado.PENDIENTE:
            trabajo.estado = TrabajoMaestranza.Estado.EN_PROGRESO
        trabajo.save()

    @action(detail=True, methods=['post'], url_path='etapas', permission_classes=[EsAdmin])
    def crear_etapas(self, request, pk=None):
        """Agrega una o varias etapas: {"nombre": "..."} o {"nombres": ["...", "..."]}."""
        trabajo = self.get_object()
        error = self._error_proyecto(request, trabajo)
        if error:
            return error
        nombres = request.data.get('nombres')
        if not isinstance(nombres, list):
            nombres = [request.data.get('nombre') or '']
        nombres = [str(n).strip()[:150] for n in nombres if str(n).strip()]
        if not nombres:
            return Response({'error': 'Escribe el nombre de la etapa'}, status=400)
        ultimo = trabajo.etapas.aggregate(m=models.Max('orden'))['m'] or 0
        for i, nombre in enumerate(nombres, start=1):
            EtapaProyecto.objects.create(trabajo=trabajo, nombre=nombre, orden=ultimo + i)
        self._recalcular_avance(trabajo)
        return Response(TrabajoMaestranzaSerializer(trabajo).data, status=201)

    @action(detail=True, methods=['patch', 'delete'], url_path=r'etapas/(?P<etapa_id>\d+)',
            permission_classes=[EsAdmin])
    def etapa_detalle(self, request, pk=None, etapa_id=None):
        trabajo = self.get_object()
        error = self._error_proyecto(request, trabajo)
        if error:
            return error
        etapa = trabajo.etapas.filter(pk=etapa_id).first()
        if not etapa:
            return Response({'error': 'Etapa no encontrada'}, status=404)

        if request.method == 'DELETE':
            etapa.delete()
            self._recalcular_avance(trabajo)
            return Response(TrabajoMaestranzaSerializer(trabajo).data)

        recien_completada = False
        if 'nombre' in request.data:
            nombre = str(request.data['nombre']).strip()[:150]
            if not nombre:
                return Response({'error': 'El nombre no puede quedar vacío'}, status=400)
            etapa.nombre = nombre
        if 'estado' in request.data:
            estado = request.data['estado']
            if estado not in EtapaProyecto.Estado.values:
                return Response({'error': 'Estado inválido'}, status=400)
            recien_completada = (estado == EtapaProyecto.Estado.COMPLETADA
                                 and etapa.estado != EtapaProyecto.Estado.COMPLETADA)
            etapa.estado = estado
            etapa.fecha_completada = (
                (etapa.fecha_completada or timezone.now())
                if estado == EtapaProyecto.Estado.COMPLETADA else None
            )
        etapa.save()

        mover = request.data.get('mover')
        if mover in ('arriba', 'abajo'):
            etapas = list(trabajo.etapas.all())
            i = next(idx for idx, e in enumerate(etapas) if e.pk == etapa.pk)
            j = i - 1 if mover == 'arriba' else i + 1
            if 0 <= j < len(etapas):
                etapas[i], etapas[j] = etapas[j], etapas[i]
            for orden, e in enumerate(etapas, start=1):
                if e.orden != orden:
                    EtapaProyecto.objects.filter(pk=e.pk).update(orden=orden)

        self._recalcular_avance(trabajo)
        if recien_completada and trabajo.cliente:
            enviar_push(
                trabajo.cliente,
                f'Proyecto #{trabajo.correlativo}: etapa completada',
                f'✅ {etapa.nombre} — avance {trabajo.avance}%',
                '/cliente',
            )
        return Response(TrabajoMaestranzaSerializer(trabajo).data)


class SolicitudMaterialViewSet(viewsets.ModelViewSet):
    serializer_class = SolicitudMaterialSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        qs = SolicitudMaterial.objects.select_related(
            'trabajo__cliente__empresa', 'solicitante'
        ).filter(SOLICITUD_SIN_TRABAJO_EN_PAPELERA)
        if user.rol == 'ADMIN':
            return qs.order_by('-created_at')
        elif user.rol == 'TRABAJADOR':
            from django.db.models import Q
            return qs.filter(
                Q(trabajo__asignado_a=user) | Q(solicitante=user)
            ).order_by('-created_at')
        return SolicitudMaterial.objects.none()

    def _resolver(self, solicitud, lugar_compra=''):
        from django.utils import timezone
        solicitud.estado = 'RECIBIDO'
        solicitud.lugar_compra = lugar_compra
        solicitud.resuelto_en = timezone.now()
        solicitud.save()
        if solicitud.trabajo:
            solicitud.trabajo.retrasado = False
            solicitud.trabajo.save()

        # Avisa por push a quien la haya originado (trabajo asignado o solicitante suelto)
        destinatario = None
        if solicitud.trabajo and solicitud.trabajo.asignado_a:
            destinatario = solicitud.trabajo.asignado_a
        elif solicitud.solicitante:
            destinatario = solicitud.solicitante
        if destinatario:
            enviar_push(
                destinatario,
                'Solicitud resuelta',
                solicitud.descripcion[:80],
                '/trabajador'
            )

    def _puede_operar_solicitud(self, request, solicitud):
        user = request.user
        if user.rol == 'ADMIN':
            return True
        if solicitud.trabajo:
            return solicitud.trabajo.asignado_a_id == user.id
        return solicitud.solicitante_id == user.id

    @action(detail=False, methods=['post'], permission_classes=[permissions.IsAuthenticated])
    def solicitar(self, request):
        """
        Pedido suelto de herramienta/material, sin trabajo asociado.
        Queda registrado quién lo pidió (solicitante) y cuándo (created_at),
        a modo de evidencia.
        """
        descripcion = (request.data.get('descripcion') or '').strip()
        if not descripcion:
            return Response({'error': 'Escribe qué necesitas'}, status=400)

        solicitud = SolicitudMaterial.objects.create(
            solicitante=request.user, descripcion=descripcion
        )
        _notificar_admins_push(
            'Nueva solicitud de herramienta/material',
            f'{request.user.username}: {descripcion[:80]}',
            '/admin'
        )
        return Response(SolicitudMaterialSerializer(solicitud).data, status=201)

    @action(detail=True, methods=['patch'], permission_classes=[permissions.IsAuthenticated])
    def hay_en_bodega(self, request, pk=None):
        solicitud = self.get_object()
        if not self._puede_operar_solicitud(request, solicitud):
            return Response({'error': 'No autorizado'}, status=403)
        self._resolver(solicitud, lugar_compra='Bodega propia')
        return Response(SolicitudMaterialSerializer(solicitud).data)

    @action(detail=True, methods=['patch'], permission_classes=[EsAdmin])
    def enviar_a_compras(self, request, pk=None):
        solicitud = self.get_object()
        solicitud.estado = 'PENDIENTE'
        solicitud.save()
        return Response(SolicitudMaterialSerializer(solicitud).data)

    @action(detail=True, methods=['patch'], permission_classes=[permissions.IsAuthenticated])
    def marcar_recibido(self, request, pk=None):
        solicitud = self.get_object()
        if not self._puede_operar_solicitud(request, solicitud):
            return Response({'error': 'No autorizado'}, status=403)
        lugar_compra = request.data.get('lugar_compra', '')
        self._resolver(solicitud, lugar_compra=lugar_compra)
        return Response(SolicitudMaterialSerializer(solicitud).data)


class MaquinaViewSet(RegistraEliminacionMixin, viewsets.ModelViewSet):
    queryset = Maquina.objects.select_related('categoria_fk')
    serializer_class = MaquinaSerializer
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]
    historial_tipo = 'Máquina'

    def historial_descripcion(self, instance):
        return instance.nombre

    def get_permissions(self):
        if self.action in ['create', 'update', 'partial_update', 'destroy']:
            return [EsAdmin()]
        return [permissions.IsAuthenticated()]

    @action(detail=True, methods=['get'], permission_classes=[permissions.IsAuthenticated])
    def cotizar(self, request, pk=None):
        from datetime import date

        maquina = self.get_object()
        fecha_inicio_str = request.query_params.get('fecha_inicio')
        fecha_fin_str = request.query_params.get('fecha_fin')
        modalidad = request.query_params.get('modalidad', 'RETIRO')

        if not fecha_inicio_str or not fecha_fin_str:
            return Response({'error': 'Faltan fecha_inicio y fecha_fin'}, status=400)

        try:
            fecha_inicio = date.fromisoformat(fecha_inicio_str)
            fecha_fin = date.fromisoformat(fecha_fin_str)
        except ValueError:
            return Response({'error': 'Formato de fecha inválido'}, status=400)

        if fecha_fin < fecha_inicio:
            return Response({'error': 'La fecha de término no puede ser anterior a la de inicio'}, status=400)

        resultado = maquina.calcular_precio(fecha_inicio, fecha_fin, con_despacho=(modalidad == 'DESPACHO'))

        if resultado is None:
            return Response(
                {'error': 'La máquina no tiene configurada la tarifa para esta duración'}, status=400
            )

        return Response(resultado)

class CategoriaMaquinaViewSet(RegistraEliminacionMixin, viewsets.ModelViewSet):
    queryset = CategoriaMaquina.objects.all()
    serializer_class = CategoriaMaquinaSerializer
    parser_classes = [MultiPartParser, FormParser]
    permission_classes = [permissions.IsAuthenticated]
    historial_tipo = 'Categoría de máquina'

    def historial_descripcion(self, instance):
        return instance.nombre

    def get_permissions(self):
        if self.action in ['create', 'update', 'partial_update', 'destroy']:
            return [EsAdmin()]
        return [permissions.IsAuthenticated()]


class ReservaMaquinaViewSet(RegistraEliminacionMixin, viewsets.ModelViewSet):
    serializer_class = ReservaMaquinaSerializer
    permission_classes = [permissions.IsAuthenticated]
    historial_tipo = 'Reserva de máquina'

    def historial_descripcion(self, instance):
        return f"{instance.maquina.nombre} — {instance.cliente.username} ({instance.fecha_inicio} a {instance.fecha_fin})"

    def get_queryset(self):
        user = self.request.user
        qs = ReservaMaquina.objects.select_related('maquina', 'cliente__empresa', 'responsable')
        if user.rol == 'ADMIN':
            cliente_id = self.request.query_params.get('cliente')
            if cliente_id:
                qs = qs.filter(cliente_id=cliente_id)
            return qs.order_by('-created_at')
        return qs.filter(cliente=user).order_by('-created_at')

    def perform_create(self, serializer):
        from django.utils import timezone

        fecha_inicio = serializer.validated_data['fecha_inicio']
        fecha_fin = serializer.validated_data['fecha_fin']
        maquina = serializer.validated_data['maquina']
        modalidad = serializer.validated_data.get('modalidad_entrega', 'RETIRO')

        cotizacion = maquina.calcular_precio(fecha_inicio, fecha_fin, con_despacho=(modalidad == 'DESPACHO'))

        extra = {}
        if cotizacion:
            extra = {
                'dias': cotizacion['dias'],
                'tarifa_aplicada': cotizacion['tarifa_aplicada'],
                'precio_neto': cotizacion['precio_neto'],
                'precio_despacho': cotizacion['precio_despacho'],
                'iva': cotizacion['iva'],
                'precio_total': cotizacion['precio_total'],
            }

        reserva = serializer.save(
            cliente=self.request.user,
            estado='PENDIENTE',
            fecha_aceptacion_terminos=timezone.now(),
            **extra
        )
        _notificar_reserva_maquina(reserva)

    def get_permissions(self):
        if self.action in ['update', 'partial_update', 'destroy']:
            return [EsAdmin()]
        return super().get_permissions()  # respeta permission_classes de cada @action

    def destroy(self, request, *args, **kwargs):
        reserva = self.get_object()
        if reserva.estado != 'RECHAZADA':
            return Response(
                {'error': 'Solo se pueden eliminar reservas rechazadas.'},
                status=400,
            )
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=['patch'], permission_classes=[EsAdmin])
    def cambiar_estado(self, request, pk=None):
        reserva = self.get_object()
        nuevo_estado = request.data.get('estado')
        if nuevo_estado not in ['APROBADA', 'RECHAZADA', 'PENDIENTE']:
            return Response({'error': 'Estado inválido'}, status=400)

        estado_anterior = reserva.estado
        reserva.estado = nuevo_estado
        reserva.save()

        if nuevo_estado == 'APROBADA' and estado_anterior != 'APROBADA':
            _notificar_reserva_aprobada(reserva)
        elif nuevo_estado == 'RECHAZADA' and estado_anterior != 'RECHAZADA':
            enviar_push(
                reserva.cliente,
                'Arriendo rechazado',
                f'{reserva.maquina.nombre} — tu solicitud fue rechazada.',
                '/cliente'
            )

        return Response(ReservaMaquinaSerializer(reserva).data)

    @action(detail=False, methods=['post'], permission_classes=[permissions.IsAuthenticated])
    def marcar_vistas(self, request):
        """El cliente llama esto al entrar a la sección de arriendos, para
        limpiar el contador de aprobaciones pendientes de revisar."""
        ReservaMaquina.objects.filter(
            cliente=request.user, estado='APROBADA', visto=False
        ).update(visto=True)
        return Response({'ok': True})


class ProductoFerreteriaViewSet(RegistraEliminacionMixin, viewsets.ModelViewSet):
    serializer_class = ProductoFerreteriaSerializer
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    permission_classes = [permissions.IsAuthenticated]
    historial_tipo = 'Producto de ferretería'

    def historial_descripcion(self, instance):
        return f"{instance.nombre} (SKU: {instance.sku or '-'})"

    def get_queryset(self):
        qs = ProductoFerreteria.objects.all()
        user = self.request.user
        # Los clientes solo ven productos activos; el admin ve todo (para poder reactivar)
        if user.rol != 'ADMIN':
            qs = qs.filter(activo=True)
        categoria = self.request.query_params.get('categoria')
        if categoria:
            qs = qs.filter(categoria=categoria)
        return qs

    def get_permissions(self):
        if self.action in ['create', 'update', 'partial_update', 'destroy']:
            return [EsAdmin()]
        return [permissions.IsAuthenticated()]


class PedidoFerreteriaViewSet(RegistraEliminacionMixin, viewsets.ModelViewSet):
    serializer_class = PedidoFerreteriaSerializer
    permission_classes = [permissions.IsAuthenticated]
    historial_tipo = 'Pedido de ferretería'

    def historial_descripcion(self, instance):
        empresa = instance.cliente.empresa.nombre if instance.cliente.empresa else instance.cliente.username
        return f"{instance.get_categoria_display()} — {empresa}"

    def get_queryset(self):
        user = self.request.user
        qs = PedidoFerreteria.objects.select_related(
            'cliente__empresa', 'responsable'
        ).prefetch_related('items')
        if user.rol == 'ADMIN':
            categoria = self.request.query_params.get('categoria')
            if categoria:
                qs = qs.filter(categoria=categoria)
            return qs
        return qs.filter(cliente=user)

    def get_permissions(self):
        if self.action in ['update', 'partial_update', 'destroy']:
            return [EsAdmin()]
        return super().get_permissions()  # respeta permission_classes de cada @action

    @action(detail=False, methods=['post'], permission_classes=[permissions.IsAuthenticated])
    def solicitar(self, request):
        user = request.user
        if user.rol != 'CLIENTE':
            return Response({'error': 'No autorizado'}, status=403)

        categoria = request.data.get('categoria')
        if categoria not in [PedidoFerreteria.Categoria.INSUMOS, PedidoFerreteria.Categoria.REPUESTOS]:
            return Response({'error': 'Categoría inválida'}, status=400)

        responsable_id = request.data.get('responsable')
        if not responsable_id:
            return Response({'error': 'Selecciona quién de tu empresa encarga este pedido'}, status=400)
        try:
            responsable = Responsable.objects.get(id=responsable_id, empresa=user.empresa)
        except Responsable.DoesNotExist:
            return Response({'error': 'Responsable inválido'}, status=400)

        centro_costo = (request.data.get('centro_costo') or '').strip()
        if not centro_costo:
            return Response({'error': 'Falta el centro de costo'}, status=400)

        items = request.data.get('items', [])
        if not items:
            return Response({'error': 'El carrito está vacío'}, status=400)

        pedido = PedidoFerreteria.objects.create(
            cliente=user, responsable=responsable, categoria=categoria, centro_costo=centro_costo
        )
        for item in items:
            producto_id = item.get('producto_id') or None
            producto_obj = ProductoFerreteria.objects.filter(id=producto_id).first() if producto_id else None
            ItemPedidoFerreteria.objects.create(
                pedido=pedido,
                producto=producto_obj,
                nombre=item.get('nombre', ''),
                sku=producto_obj.sku if producto_obj else '',
                precio=producto_obj.precio if producto_obj else None,
                cantidad=item.get('cantidad', 1),
            )

        _notificar_pedido_ferreteria(pedido)

        return Response(PedidoFerreteriaSerializer(pedido).data, status=201)

    @action(detail=True, methods=['patch'], permission_classes=[EsAdmin])
    def marcar_revisado(self, request, pk=None):
        pedido = self.get_object()
        pedido.estado = 'REVISADO'
        pedido.save()
        enviar_push(
            pedido.cliente,
            'Pedido revisado',
            f'{pedido.get_categoria_display()} — tu pedido fue revisado.',
            '/cliente'
        )
        return Response(PedidoFerreteriaSerializer(pedido).data)


class ProductoFlexibleViewSet(RegistraEliminacionMixin, viewsets.ModelViewSet):
    serializer_class = ProductoFlexibleSerializer
    permission_classes = [permissions.IsAuthenticated]
    historial_tipo = 'Producto Flexible'

    def historial_descripcion(self, instance):
        return str(instance)

    def get_queryset(self):
        qs = ProductoFlexible.objects.all()
        user = self.request.user
        if user.rol != 'ADMIN':
            qs = qs.filter(activo=True)
        categoria = self.request.query_params.get('categoria')
        if categoria:
            qs = qs.filter(categoria=categoria)
        return qs

    def list(self, request, *args, **kwargs):
        # Orden en Python: el diámetro es texto ('1/4"', '1"') y la base de
        # datos no lo puede ordenar de menor a mayor.
        productos = sorted(self.filter_queryset(self.get_queryset()), key=ProductoFlexible.clave_orden)
        return Response(self.get_serializer(productos, many=True).data)

    def get_permissions(self):
        if self.action in ['create', 'update', 'partial_update', 'destroy']:
            return [EsAdmin()]
        return [permissions.IsAuthenticated()]

    @action(detail=False, methods=['get'])
    def stock_bajo(self, request):
        productos = sorted(ProductoFlexible.con_stock_bajo(), key=ProductoFlexible.clave_orden)
        serializer = self.get_serializer(productos, many=True)
        return Response(serializer.data)

class ProductoGasViewSet(RegistraEliminacionMixin, viewsets.ModelViewSet):
    serializer_class = ProductoGasSerializer
    permission_classes = [permissions.IsAuthenticated]
    historial_tipo = 'Producto de Gas'

    def historial_descripcion(self, instance):
        return str(instance)

    def get_queryset(self):
        qs = ProductoGas.objects.all()
        if self.request.user.rol != 'ADMIN':
            qs = qs.filter(activo=True)
        return qs

    def get_permissions(self):
        if self.action in ['create', 'update', 'partial_update', 'destroy']:
            return [EsAdmin()]
        return [permissions.IsAuthenticated()]

    @action(detail=False, methods=['get'])
    def stock_bajo(self, request):
        productos = ProductoGas.objects.filter(stock_actual__lte=models.F('stock_minimo'), activo=True)
        serializer = self.get_serializer(productos, many=True)
        return Response(serializer.data)


class PedidoGasViewSet(RegistraEliminacionMixin, viewsets.ModelViewSet):
    serializer_class = PedidoGasSerializer
    permission_classes = [permissions.IsAuthenticated]
    historial_tipo = 'Pedido de Gas'

    def historial_descripcion(self, instance):
        empresa = instance.cliente.empresa.nombre if instance.cliente.empresa else instance.cliente.username
        return f"Gas Licuado — {empresa}"

    def get_queryset(self):
        user = self.request.user
        qs = PedidoGas.objects.select_related(
            'cliente__empresa', 'responsable'
        ).prefetch_related('items')
        if user.rol == 'ADMIN':
            return qs
        return qs.filter(cliente=user)

    def get_permissions(self):
        if self.action in ['update', 'partial_update', 'destroy']:
            return [EsAdmin()]
        return [permissions.IsAuthenticated()]

    @action(detail=False, methods=['post'], permission_classes=[permissions.IsAuthenticated])
    def solicitar(self, request):
        user = request.user
        if user.rol != 'CLIENTE':
            return Response({'error': 'No autorizado'}, status=403)

        responsable_id = request.data.get('responsable')
        if not responsable_id:
            return Response({'error': 'Selecciona quién de tu empresa encarga este pedido'}, status=400)
        try:
            responsable = Responsable.objects.get(id=responsable_id, empresa=user.empresa)
        except Responsable.DoesNotExist:
            return Response({'error': 'Responsable inválido'}, status=400)

        centro_costo = (request.data.get('centro_costo') or '').strip()
        if not centro_costo:
            return Response({'error': 'Falta el centro de costo'}, status=400)

        items = request.data.get('items', [])
        if not items:
            return Response({'error': 'El carrito está vacío'}, status=400)

        pedido = PedidoGas.objects.create(cliente=user, responsable=responsable, centro_costo=centro_costo)
        for item in items:
            producto_id = item.get('producto_id') or None
            producto_obj = ProductoGas.objects.filter(id=producto_id).first() if producto_id else None
            ItemPedidoGas.objects.create(
                pedido=pedido,
                producto=producto_obj,
                nombre=item.get('nombre', ''),
                precio=producto_obj.precio if producto_obj else None,
                cantidad=item.get('cantidad', 1),
            )

        _notificar_admins_push(
            'Nuevo pedido de Gas Licuado',
            f'{user.empresa.nombre if user.empresa else user.username} — {len(items)} ítem(s)',
            '/admin'
        )

        return Response(PedidoGasSerializer(pedido).data, status=201)

    @action(detail=True, methods=['patch'], permission_classes=[EsAdmin])
    def marcar_revisado(self, request, pk=None):
        pedido = self.get_object()
        if pedido.estado != 'REVISADO':
            for item in pedido.items.all():
                if item.producto:
                    item.producto.stock_actual = max(0, item.producto.stock_actual - item.cantidad)
                    item.producto.save()
            pedido.estado = 'REVISADO'
            pedido.save()
            enviar_push(
                pedido.cliente,
                'Pedido de gas revisado',
                'Tu pedido de Gas Licuado fue revisado.',
                '/cliente'
            )
        return Response(PedidoGasSerializer(pedido).data)

class ResumenPendientesView(APIView):
    """Cuenta de ítems pendientes por sección, para las alertas del panel admin."""
    permission_classes = [EsAdmin]

    def get(self, request):
        maestranza_por_aprobar_o_asignar = TrabajoMaestranza.objects.filter(
            models.Q(aprobado=False) | models.Q(estado='PENDIENTE', asignado_a__isnull=True)
        ).exclude(estado='TERMINADO').count()

        solicitudes_por_revisar = SolicitudMaterial.objects.filter(
            SOLICITUD_SIN_TRABAJO_EN_PAPELERA, estado='REVISION'
        ).count()

        comentarios_sin_ver = ComentarioTrabajo.objects.filter(
            visto_admin=False, trabajo__eliminado_en__isnull=True
        ).count()
        comentarios_sin_ver += EntradaBitacora.objects.filter(
            visto_admin=False, trabajo__eliminado_en__isnull=True
        ).count()

        return Response({
            'maestranza': maestranza_por_aprobar_o_asignar + solicitudes_por_revisar + comentarios_sin_ver,
            'ferreteria': PedidoFerreteria.objects.filter(
                estado=PedidoFerreteria.Estado.PENDIENTE
            ).count(),
            'flexibles': ProductoFlexible.con_stock_bajo().filter(activo=True).count(),
            'maquinas': ReservaMaquina.objects.filter(
                estado=ReservaMaquina.Estado.PENDIENTE
            ).count(),
            'compras': SolicitudMaterial.objects.filter(
                SOLICITUD_SIN_TRABAJO_EN_PAPELERA, estado='PENDIENTE'
            ).count(),
        })

class ResumenClienteView(APIView):
    """
    Cuenta de pendientes por revisar para el cliente logueado, usada para
    las alertas numéricas en los banners de la pantalla de inicio:
      - maestranza: trabajos TERMINADOS a los que aún no eligió retiro/despacho
      - arriendos: reservas APROBADAS que todavía no ha visto
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        user = request.user
        if user.rol != 'CLIENTE':
            return Response({'maestranza': 0, 'arriendos': 0})

        maestranza = TrabajoMaestranza.objects.filter(
            cliente=user, estado='TERMINADO', modalidad_entrega__isnull=True
        ).count()

        arriendos = ReservaMaquina.objects.filter(
            cliente=user, estado='APROBADA', visto=False
        ).count()

        return Response({'maestranza': maestranza, 'arriendos': arriendos})

class CotizacionViewSet(PapeleraMixin, viewsets.ModelViewSet):
    serializer_class = CotizacionSerializer
    permission_classes = [EsAdmin]
    historial_tipo = 'Cotización'

    def historial_descripcion(self, instance):
        nombre = instance.empresa.nombre if instance.empresa else (instance.mandante or 'Sin empresa')
        return f"Folio {instance.folio} — {nombre}"

    @staticmethod
    def _orden_trabajo(instance):
        """Mismo texto de "Orden de trabajo" que sale en el PDF."""
        if instance.trabajo:
            return f"#{instance.trabajo.correlativo} {instance.trabajo.get_categoria_display()}"
        if instance.reserva_maquina:
            return f"Arriendo — {instance.reserva_maquina.maquina.nombre}"
        if instance.pedido_ferreteria:
            return f"Pedido — {instance.pedido_ferreteria.get_categoria_display()}"
        if instance.pedido_gas:
            return 'Pedido — Gas Licuado'
        return instance.orden_trabajo_manual or None

    def historial_detalle(self, instance):
        items = [
            f"{it.get('detalle') or '-'} (x{it.get('cantidad') or 1})"
            for it in (instance.items or []) if isinstance(it, dict)
        ]
        total = f"${instance.total:,.0f}".replace(',', '.') if instance.total is not None else None
        return {
            # Se muestran en el historial para reconocer cuál cotización era.
            'orden_trabajo': self._orden_trabajo(instance),
            'descripcion_trabajo': instance.trabajo.descripcion if instance.trabajo else None,
            'obra': instance.obra or None,
            'items_resumen': ', '.join(items) or None,
            'total': total,
            # Copia completa (no se muestra en pantalla) para poder
            # reconstruirla después de eliminarla definitivamente.
            'datos': {
                'folio': instance.folio,
                'empresa_id': instance.empresa_id,
                'trabajo_id': instance.trabajo_id,
                'reserva_maquina_id': instance.reserva_maquina_id,
                'pedido_ferreteria_id': instance.pedido_ferreteria_id,
                'pedido_gas_id': instance.pedido_gas_id,
                'creado_por_id': instance.creado_por_id,
                'cliente_email': instance.cliente_email,
                'orden_trabajo_manual': instance.orden_trabajo_manual,
                'obra': instance.obra,
                'mandante': instance.mandante,
                'lugar_trabajo': instance.lugar_trabajo,
                'validez_dias': instance.validez_dias,
                'items': instance.items,
                'notas': instance.notas,
                'subtotal': str(instance.subtotal),
                'iva': str(instance.iva),
                'total': str(instance.total),
                'created_at': instance.created_at.isoformat() if instance.created_at else None,
            },
        }

    def get_queryset(self):
        base = self.get_queryset_papelera() if self.en_papelera() else Cotizacion.objects.all()
        return base.select_related(
            'trabajo', 'empresa', 'reserva_maquina__maquina', 'pedido_ferreteria'
        ).prefetch_related('empresa__clientes', 'trabajo__fotos')

    def _resolver_empresa(self, serializer, instance=None):
        empresa = serializer.validated_data.get('empresa')
        if empresa:
            return empresa

        trabajo = serializer.validated_data.get('trabajo') or (instance.trabajo if instance else None)
        reserva_maquina = serializer.validated_data.get('reserva_maquina') or (instance.reserva_maquina if instance else None)
        pedido_ferreteria = serializer.validated_data.get('pedido_ferreteria') or (instance.pedido_ferreteria if instance else None)
        pedido_gas = serializer.validated_data.get('pedido_gas') or (instance.pedido_gas if instance else None)

        if trabajo and trabajo.cliente:
            return trabajo.cliente.empresa
        if reserva_maquina and reserva_maquina.cliente:
            return reserva_maquina.cliente.empresa
        if pedido_ferreteria and pedido_ferreteria.cliente:
            return pedido_ferreteria.cliente.empresa
        if pedido_gas and pedido_gas.cliente:
            return pedido_gas.cliente.empresa

        return empresa  # queda None solo si es plantilla sin empresa elegida

    @staticmethod
    def _verificar_editable(cotizacion):
        """Corta la edición/eliminación si la cotización está bloqueada o facturada."""
        if cotizacion.facturada:
            raise PermissionDenied(
                f'La cotización {cotizacion.folio} está cerrada (factura N° {cotizacion.numero_factura}) y no se puede modificar.'
            )
        if cotizacion.bloqueada:
            raise PermissionDenied(
                f'La cotización {cotizacion.folio} está bloqueada. Desbloquéala con la clave para modificarla.'
            )

    def perform_create(self, serializer):
        empresa = self._resolver_empresa(serializer)
        # Se crea bloqueada (default del modelo): generar la cotización la bloquea.
        serializer.save(empresa=empresa, creado_por=self.request.user)

    def perform_update(self, serializer):
        self._verificar_editable(serializer.instance)
        empresa = self._resolver_empresa(serializer, instance=serializer.instance)
        # Al guardar los cambios se vuelve a generar el PDF: queda bloqueada de nuevo.
        serializer.save(empresa=empresa, bloqueada=True)

    def perform_destroy(self, instance):
        # Manda a la papelera (PapeleraMixin); las bloqueadas/facturadas no se eliminan.
        self._verificar_editable(instance)
        super().perform_destroy(instance)

    @action(detail=True, methods=['patch'])
    def vincular_trabajo(self, request, pk=None):
        """
        Cambia solo el trabajo de maestranza al que corresponde la cotización
        (o la deja sin trabajo con trabajo=null). No toca ítems ni montos, por
        eso se permite aunque esté bloqueada o facturada: sirve para volver a
        asociar cotizaciones cuyo trabajo se borró.
        """
        cotizacion = self.get_object()
        if cotizacion.reserva_maquina_id or cotizacion.pedido_ferreteria_id or cotizacion.pedido_gas_id:
            return Response({'error': 'Esta cotización no es de Maestranza.'}, status=400)

        trabajo_id = request.data.get('trabajo')
        trabajo = None
        if trabajo_id:
            trabajo = TrabajoMaestranza.objects.select_related('cliente__empresa').filter(pk=trabajo_id).first()
            if not trabajo:
                return Response({'error': 'El trabajo no existe o está en la papelera.'}, status=400)
            empresa_trabajo = trabajo.cliente.empresa_id if trabajo.cliente else None
            if cotizacion.empresa_id and empresa_trabajo != cotizacion.empresa_id:
                return Response({'error': 'El trabajo es de otra empresa que la cotización.'}, status=400)

        cotizacion.trabajo = trabajo
        campos = ['trabajo']
        if trabajo and not cotizacion.empresa_id and trabajo.cliente and trabajo.cliente.empresa_id:
            cotizacion.empresa_id = trabajo.cliente.empresa_id
            campos.append('empresa')
        cotizacion.save(update_fields=campos)
        return Response(self.get_serializer(cotizacion).data)

    @action(detail=True, methods=['patch'], permission_classes=[EsAdmin])
    def desbloquear(self, request, pk=None):
        cotizacion = self.get_object()
        if cotizacion.facturada:
            return Response(
                {'error': 'La cotización ya está facturada: quedó cerrada y no se puede desbloquear.'}, status=400
            )
        clave = request.data.get('clave') or ''
        if not request.user.check_password(clave):
            return Response({'error': 'Clave incorrecta.'}, status=400)
        cotizacion.bloqueada = False
        cotizacion.save(update_fields=['bloqueada'])
        return Response(self.get_serializer(cotizacion).data)

    @action(detail=True, methods=['patch'], permission_classes=[EsAdmin])
    def bloquear(self, request, pk=None):
        cotizacion = self.get_object()
        cotizacion.bloqueada = True
        cotizacion.save(update_fields=['bloqueada'])
        return Response(self.get_serializer(cotizacion).data)

    @action(detail=True, methods=['patch'], permission_classes=[EsAdmin])
    def registrar_factura(self, request, pk=None):
        cotizacion = self.get_object()
        if cotizacion.facturada:
            return Response({'error': 'Esta cotización ya tiene factura registrada.'}, status=400)
        numero = (request.data.get('numero_factura') or '').strip()
        if not numero:
            return Response({'error': 'Ingresa el número de factura.'}, status=400)
        if len(numero) > 50:
            return Response({'error': 'El número de factura es demasiado largo.'}, status=400)
        cotizacion.numero_factura = numero
        cotizacion.fecha_factura = timezone.now()
        cotizacion.bloqueada = True
        cotizacion.save(update_fields=['numero_factura', 'fecha_factura', 'bloqueada'])
        return Response(self.get_serializer(cotizacion).data)

    @action(detail=True, methods=['patch'], permission_classes=[EsAdmin])
    def corregir_factura(self, request, pk=None):
        """
        Corrige el N° de factura mal ingresado, con la contraseña del admin.
        Con un número nuevo lo reemplaza (conserva la fecha de facturación);
        vacío quita la factura y la cotización vuelve a quedar solo bloqueada.
        """
        cotizacion = self.get_object()
        if not cotizacion.facturada:
            return Response({'error': 'Esta cotización no tiene factura registrada.'}, status=400)
        clave = request.data.get('clave') or ''
        if not request.user.check_password(clave):
            return Response({'error': 'Clave incorrecta.'}, status=400)
        numero = (request.data.get('numero_factura') or '').strip()
        if len(numero) > 50:
            return Response({'error': 'El número de factura es demasiado largo.'}, status=400)
        cotizacion.numero_factura = numero
        if not numero:
            cotizacion.fecha_factura = None
        cotizacion.bloqueada = True
        cotizacion.save(update_fields=['numero_factura', 'fecha_factura', 'bloqueada'])
        return Response(self.get_serializer(cotizacion).data)

    @action(detail=True, methods=['post'], permission_classes=[EsAdmin])
    def enviar_correo(self, request, pk=None):
        cotizacion = self.get_object()

        pdf_base64 = request.data.get('pdf_base64')
        if not pdf_base64:
            return Response({'error': 'Falta el PDF de la cotización'}, status=400)

                # Se usa el email del Usuario (cliente) logueado que pertenece a
        # esa Empresa — es el correo real de contacto, no el de Empresa.email
        # (ese campo no se está usando/cargando). Si por algún motivo la
        # empresa no tiene ningún cliente con email, cae a cliente_email
        # (cotizaciones tipo "persona sin empresa").
        empresa = cotizacion.empresa
        email_destino = None

        if empresa:
            cliente_empresa = empresa.clientes.exclude(email='').first()
            if cliente_empresa:
                email_destino = cliente_empresa.email

        if not email_destino and cotizacion.cliente_email:
            email_destino = cotizacion.cliente_email

        if not email_destino:
            return Response(
                {'error': 'No hay un email de destino cargado para esta cotización. '
                          'Agrega el email al usuario de esa empresa en Usuarios.'},
                status=400,
            )

        try:
            if ',' in pdf_base64:
                pdf_base64 = pdf_base64.split(',', 1)[1]
            pdf_bytes = base64.b64decode(pdf_base64)
        except Exception:
            return Response({'error': 'El PDF recibido no es válido'}, status=400)

        destinatarios = [email_destino, FACTURACION_EMAIL]
        nombre_destino = empresa.nombre if empresa else cotizacion.mandante
        total_fmt = f'${cotizacion.total:,.0f}'.replace(',', '.')

        texto_plano = (
            f'Hola,\n\n'
            f'Te compartimos la cotización folio {cotizacion.folio}'
            + (f' para la obra "{cotizacion.obra}"' if cotizacion.obra else '') + '.\n\n'
            f'Total: {total_fmt} (IVA incluido)\n\n'
            f'Encuentras el detalle completo en el PDF adjunto.\n\n'
            f'Ararat Estructuras Metálicas'
        )

        celda_borde = 'padding:8px 12px; border:1px solid #d1d5db; text-align:left;'
        html = f'''
        <html>
        <body style="margin:0; padding:0; background-color:#f3f4f6; font-family: Arial, Helvetica, sans-serif;">
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color:#f3f4f6; padding:24px 0;">
            <tr>
              <td align="center">
                <table role="presentation" width="480" cellpadding="0" cellspacing="0" style="background-color:#ffffff; border-radius:8px; overflow:hidden; box-shadow:0 1px 3px rgba(0,0,0,0.1);">
                  <tr>
                    <td style="background-color:#0f0f0f; padding:18px 24px;">
                      <table role="presentation" cellpadding="0" cellspacing="0">
                        <tr>
                          <td style="vertical-align:middle; padding-right:12px;">
                            <img src="{LOGO_URL}" alt="Ararat" height="48" style="display:block; height:48px; width:auto;">
                          </td>
                          <td style="vertical-align:middle;">
                            <span style="color:#ffffff; font-size:16px; font-weight:bold;">COTIZACIÓN {cotizacion.folio}</span>
                          </td>
                        </tr>
                      </table>
                    </td>
                  </tr>
                  <tr>
                    <td style="background-color:#be1e1e; height:4px; font-size:0; line-height:0;">&nbsp;</td>
                  </tr>
                  <tr>
                    <td style="padding:24px;">
                      <p style="margin:0 0 16px 0; font-size:15px; color:#111827;">
                        Te compartimos la cotización solicitada{f' para la obra <strong>{cotizacion.obra}</strong>' if cotizacion.obra else ''}.
                      </p>
                      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse; margin:0 0 16px 0;">
                        <tr><td style="{celda_borde} font-weight:bold; width:40%;">Empresa</td><td style="{celda_borde}">{nombre_destino}</td></tr>
                        <tr><td style="{celda_borde} font-weight:bold;">Folio</td><td style="{celda_borde}">{cotizacion.folio}</td></tr>
                        <tr><td style="{celda_borde} font-weight:bold;">Total (IVA incluido)</td><td style="{celda_borde} font-weight:bold;">{total_fmt}</td></tr>
                      </table>
                      <p style="margin:0; font-size:13px; color:#6b7280;">
                        El detalle completo va en el PDF adjunto a este correo.
                      </p>
                    </td>
                  </tr>
                  <tr>
                    <td style="background-color:#f9fafb; padding:16px 24px; border-top:1px solid #e5e7eb;">
                      <p style="margin:0; font-size:12px; color:#9ca3af;">
                        Ararat Estructuras Metálicas SPA &middot; La Rinconada de Huelquén Sitio 4 Lote B, Paine<br>
                        Este es un correo automático, no es necesario responderlo.
                      </p>
                    </td>
                  </tr>
                </table>
              </td>
            </tr>
          </table>
        </body>
        </html>
        '''

        try:
            email = EmailMultiAlternatives(
                subject=f'Cotización {cotizacion.folio} — Ararat',
                body=texto_plano,
                from_email=None,
                to=destinatarios,
            )
            email.attach_alternative(html, 'text/html')
            email.attach(f'cotizacion_{cotizacion.folio}.pdf', pdf_bytes, 'application/pdf')
            email.send(fail_silently=False)
        except Exception as e:
            return Response({'error': f'No se pudo enviar el correo: {e}'}, status=500)

        return Response({'ok': True})

class TareaAgendaViewSet(RegistraEliminacionMixin, viewsets.ModelViewSet):
    serializer_class = TareaAgendaSerializer
    permission_classes = [permissions.IsAuthenticated]
    historial_tipo = 'Tarea de agenda'

    def historial_descripcion(self, instance):
        return f"{instance.titulo} ({instance.fecha:%d-%m-%Y})"

    def get_queryset(self):
        user = self.request.user
        base = TareaAgenda.objects.select_related('asignado_a', 'trabajo__cliente__empresa')
        if user.rol == 'ADMIN':
            qs = base
        elif user.rol == 'TRABAJADOR':
            qs = base.filter(asignado_a=user)
        else:
            return TareaAgenda.objects.none()

        mes = self.request.query_params.get('mes')  # formato "YYYY-MM"
        if mes and '-' in mes:
            anio_str, mes_str = mes.split('-')
            try:
                qs = qs.filter(fecha__year=int(anio_str), fecha__month=int(mes_str))
            except ValueError:
                pass
        return qs

    def get_permissions(self):
        if self.action in ['create', 'update', 'partial_update', 'destroy']:
            return [EsAdmin()]
        return [permissions.IsAuthenticated()]

    def perform_create(self, serializer):
        tarea = serializer.save(creado_por=self.request.user)
        if tarea.asignado_a:
            enviar_push(
                tarea.asignado_a,
                'Nueva tarea en tu agenda',
                f'{tarea.titulo} — {tarea.fecha.strftime("%d/%m/%Y")}',
                '/trabajador'
            )

    @action(detail=True, methods=['patch'], permission_classes=[permissions.IsAuthenticated])
    def marcar_completada(self, request, pk=None):
        tarea = self.get_object()
        user = request.user
        if user.rol != 'ADMIN' and tarea.asignado_a_id != user.id:
            return Response({'error': 'No autorizado'}, status=403)
        tarea.completada = not tarea.completada
        tarea.save()
        return Response(TareaAgendaSerializer(tarea).data)

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def guardar_push_subscription(request):
    endpoint = request.data.get('endpoint')
    keys = request.data.get('keys', {})
    p256dh = keys.get('p256dh')
    auth = keys.get('auth')

    if not endpoint or not p256dh or not auth:
        return Response({'error': 'Datos de suscripción incompletos'}, status=400)

    # update_or_create evita duplicados si el mismo dispositivo se re-suscribe
    PushSubscription.objects.update_or_create(
        endpoint=endpoint,
        defaults={
            'usuario': request.user,
            'p256dh': p256dh,
            'auth': auth,
        }
    )
    return Response({'status': 'ok'})

TIPO_HISTORIAL_TRABAJO = 'Trabajo de Maestranza'


def _ruta_media_desde_url(url):
    """'https://api.../media/maestranza/x.jpg' -> 'maestranza/x.jpg'"""
    ruta = unquote(urlparse(url or '').path)
    media_url = settings.MEDIA_URL
    if not media_url.startswith('/'):
        media_url = '/' + media_url
    if ruta.startswith(media_url):
        return ruta[len(media_url):]
    return None


# Formatos con que se ha guardado la descripción de un trabajo borrado:
#   - desde el inicio (03-09-2026): "<Categoría> #<n> — <Empresa>"
#   - después:                      "#<n> <Categoría> - <Empresa>"
_FORMATOS_DESCRIPCION_TRABAJO = (
    re.compile(r'^#(?P<n>\d+)\s+(?P<cat>.*?)\s+[-—]\s+(?P<emp>.*)$'),
    re.compile(r'^(?P<cat>.*?)\s+#(?P<n>\d+)\s+[-—]\s+(?P<emp>.*)$'),
)


def parsear_descripcion_trabajo(texto):
    """
    Devuelve (correlativo, etiqueta de categoría, nombre de empresa) a partir
    de la descripción guardada en el historial, o None si no calza.
    """
    for patron in _FORMATOS_DESCRIPCION_TRABAJO:
        m = patron.match((texto or '').strip())
        if m:
            return int(m.group('n')), m.group('cat').strip(), m.group('emp').strip()
    return None


def info_recuperacion_trabajo(registro):
    """
    Lo que se puede deducir de un registro del historial para recuperar el
    trabajo. Los registros antiguos solo tienen la descripción
    "#<n> <Categoría> - <Empresa>", así que se interpreta ese texto; los
    nuevos traen además detalle['datos'] con los ids.
    Devuelve None si el registro no es de un trabajo de maestranza.
    """
    if registro.tipo != TIPO_HISTORIAL_TRABAJO:
        return None
    datos = (registro.detalle or {}).get('datos') or {}

    correlativo = datos.get('correlativo')
    categoria = datos.get('categoria')
    empresa_nombre = None

    partes = parsear_descripcion_trabajo(registro.descripcion)
    if partes:
        numero, etiqueta_categoria, empresa_nombre = partes
        correlativo = correlativo or numero
        if not categoria:
            etiquetas = {str(label): valor for valor, label in TrabajoMaestranza.Categoria.choices}
            categoria = etiquetas.get(etiqueta_categoria)

    empresa = None
    if datos.get('empresa_id'):
        empresa = Empresa.objects.filter(pk=datos['empresa_id']).first()
    if not empresa and empresa_nombre and empresa_nombre != '-':
        empresa = Empresa.objects.filter(nombre=empresa_nombre).first()

    clientes = list(
        Usuario.objects.filter(rol='CLIENTE', empresa=empresa).order_by('username')
    ) if empresa else []

    cliente_id = None
    if datos.get('cliente_id') and Usuario.objects.filter(pk=datos['cliente_id'], rol='CLIENTE').exists():
        cliente_id = datos['cliente_id']
    elif len(clientes) == 1:
        cliente_id = clientes[0].id

    return {
        'tipo': 'trabajo',
        'correlativo': correlativo,
        'categoria': categoria,
        'estado': datos.get('estado'),
        'empresa_id': empresa.id if empresa else None,
        'empresa_nombre': empresa.nombre if empresa else empresa_nombre,
        'cliente_id': cliente_id,
        'clientes': [
            {'id': c.id, 'nombre': f'{c.first_name} {c.last_name}'.strip() or c.username}
            for c in clientes
        ],
    }


TIPO_HISTORIAL_COTIZACION = 'Cotización'


def info_recuperacion_cotizacion(registro):
    """
    Una cotización se puede recuperar si al eliminarla definitivamente quedó
    su copia completa en detalle['datos'] (las eliminadas antes de existir la
    papelera solo guardaron "Folio X — Empresa": esas no).
    """
    if registro.tipo != TIPO_HISTORIAL_COTIZACION:
        return None
    datos = (registro.detalle or {}).get('datos') or {}
    if 'items' not in datos:
        return None
    return {'tipo': 'cotizacion', 'folio': datos.get('folio'), 'total': datos.get('total')}


def info_recuperacion(registro):
    """Qué se puede recuperar de un registro del historial (None = nada)."""
    if registro.restaurado_en:
        return None
    return info_recuperacion_trabajo(registro) or info_recuperacion_cotizacion(registro)


class HistorialEliminacionViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Solo lectura: el historial no se edita ni se borra desde la app. La única
    acción es recuperar un trabajo de maestranza que se borró (ver abajo).
    """
    queryset = HistorialEliminacion.objects.select_related('eliminado_por').all()
    serializer_class = HistorialEliminacionSerializer
    permission_classes = [EsAdmin]

    def get_queryset(self):
        qs = super().get_queryset()
        tipo = self.request.query_params.get('tipo')
        if tipo:
            qs = qs.filter(tipo=tipo)
        return qs

    @action(detail=True, methods=['post'])
    def recuperar_cotizacion(self, request, pk=None):
        """
        Recrea una cotización eliminada definitivamente desde la papelera, con
        su copia guardada en el historial: mismos ítems, montos, datos y
        fecha. Vuelve desbloqueada (así estaba cuando se eliminó: las
        bloqueadas o facturadas no se pueden eliminar).
        """
        registro = self.get_object()
        if registro.restaurado_en:
            return Response({'error': 'Esta cotización ya fue recuperada.'}, status=400)
        if not info_recuperacion_cotizacion(registro):
            return Response({'error': 'Este registro no tiene los datos para recuperar la cotización.'}, status=400)

        datos = registro.detalle['datos']
        avisos = []

        # Folio original, salvo que ya lo use otra cotización (entonces se
        # deja vacío y save() asigna uno nuevo).
        folio = datos.get('folio') or ''
        if folio and Cotizacion.todos.filter(folio=folio).exists():
            avisos.append(f'El folio {folio} ya lo usa otra cotización; se asignó uno nuevo.')
            folio = ''

        # Vínculos: solo si lo vinculado sigue existiendo.
        def existente(modelo, pk, descripcion, manager='objects'):
            if not pk:
                return None
            obj = getattr(modelo, manager).filter(pk=pk).first()
            if not obj:
                avisos.append(f'{descripcion} ya no existe: la cotización vuelve sin ese vínculo.')
            return obj

        with transaction.atomic():
            cotizacion = Cotizacion(
                folio=folio,
                empresa=existente(Empresa, datos.get('empresa_id'), 'La empresa'),
                trabajo=existente(TrabajoMaestranza, datos.get('trabajo_id'), 'El trabajo de maestranza', 'todos'),
                reserva_maquina=existente(ReservaMaquina, datos.get('reserva_maquina_id'), 'El arriendo de máquina'),
                pedido_ferreteria=existente(PedidoFerreteria, datos.get('pedido_ferreteria_id'), 'El pedido de ferretería'),
                pedido_gas=existente(PedidoGas, datos.get('pedido_gas_id'), 'El pedido de gas'),
                creado_por=Usuario.objects.filter(pk=datos.get('creado_por_id')).first() if datos.get('creado_por_id') else None,
                cliente_email=datos.get('cliente_email'),
                orden_trabajo_manual=datos.get('orden_trabajo_manual') or '',
                obra=datos.get('obra') or '',
                mandante=datos.get('mandante') or '',
                lugar_trabajo=datos.get('lugar_trabajo') or '',
                validez_dias=datos.get('validez_dias') or 10,
                items=datos.get('items') or [],
                notas=datos.get('notas') or '',
                subtotal=datos.get('subtotal') or 0,
                iva=datos.get('iva') or 0,
                total=datos.get('total') or 0,
                bloqueada=False,
            )
            cotizacion.save()
            if datos.get('created_at'):
                # Conserva su fecha original (los filtros por mes la usan).
                Cotizacion.todos.filter(pk=cotizacion.pk).update(created_at=datos['created_at'])

            registro.restaurado_en = timezone.now()
            registro.save(update_fields=['restaurado_en'])

        cotizacion.refresh_from_db()
        return Response({
            'cotizacion_id': cotizacion.id,
            'folio': cotizacion.folio,
            'avisos': avisos,
        }, status=201)

    @action(detail=True, methods=['post'])
    def recuperar_trabajo(self, request, pk=None):
        """
        Reconstruye un trabajo de maestranza borrado definitivamente a partir
        de lo que quedó guardado en el historial: número, categoría,
        descripción, centro de costo, responsable, fotos (los archivos siguen
        en el servidor) y, si se guardaron, materiales/estado/avance.
        Lo que no quedó guardado (comentarios, ficha de flexibles, fechas
        originales) no se puede recuperar.

        Body: { cliente: <id>, estado: 'PENDIENTE' | 'EN_PROGRESO' | 'TERMINADO' }
        """
        registro = self.get_object()
        info = info_recuperacion_trabajo(registro)
        if info is None:
            return Response({'error': 'Este registro no es de un trabajo de maestranza.'}, status=400)
        if registro.restaurado_en:
            return Response({'error': 'Este trabajo ya fue recuperado.'}, status=400)
        if not info['categoria']:
            return Response({'error': 'No se pudo determinar la categoría del trabajo.'}, status=400)

        cliente_id = request.data.get('cliente') or info['cliente_id']
        cliente = Usuario.objects.filter(pk=cliente_id, rol='CLIENTE').first() if cliente_id else None
        if not cliente:
            return Response({'error': 'Selecciona el cliente al que pertenece el trabajo.'}, status=400)

        estado = request.data.get('estado') or info['estado'] or TrabajoMaestranza.Estado.TERMINADO
        if estado not in TrabajoMaestranza.Estado.values:
            return Response({'error': 'Estado no válido.'}, status=400)

        detalle = registro.detalle or {}
        datos = detalle.get('datos') or {}
        avisos = []

        # Si otro trabajo de la misma empresa ya tomó ese número, se asigna
        # uno nuevo (correlativo=0 hace que save() calcule el siguiente).
        correlativo = info['correlativo'] or 0
        if correlativo and cliente.empresa_id and TrabajoMaestranza.todos.filter(
            cliente__empresa_id=cliente.empresa_id, correlativo=correlativo
        ).exists():
            avisos.append(f'El número #{correlativo} ya lo usa otro trabajo de la empresa; se asignó uno nuevo.')
            correlativo = 0

        responsable = None
        if cliente.empresa_id:
            responsables = Responsable.objects.filter(empresa_id=cliente.empresa_id)
            if datos.get('responsable_id'):
                responsable = responsables.filter(pk=datos['responsable_id']).first()
            if not responsable and detalle.get('responsable'):
                responsable = responsables.filter(nombre=detalle['responsable']).first()

        terminado = estado == TrabajoMaestranza.Estado.TERMINADO
        avance = 100 if terminado else min(int(datos.get('avance') or 0), 99)

        with transaction.atomic():
            trabajo = TrabajoMaestranza(
                cliente=cliente,
                responsable=responsable,
                correlativo=correlativo,
                categoria=info['categoria'],
                descripcion=detalle.get('descripcion_trabajo') or '(Recuperado del historial: sin descripción guardada)',
                centro_costo=detalle.get('centro_costo') or '-',
                # Un trabajo en curso o terminado ya estaba aprobado.
                aprobado=bool(datos.get('aprobado')) or estado != TrabajoMaestranza.Estado.PENDIENTE,
                estado=estado,
                avance=avance,
            )
            trabajo.save()

            # Fecha de creación/término: la mejor aproximación es la fecha en
            # que se borró (así no aparece como un trabajo nuevo de hoy).
            cambios = {'created_at': registro.fecha}
            if terminado:
                cambios['fecha_termino'] = registro.fecha
            TrabajoMaestranza.todos.filter(pk=trabajo.pk).update(**cambios)

            fotos = detalle.get('fotos') or []
            fotos_ok = 0
            for url in fotos:
                nombre = _ruta_media_desde_url(url)
                if nombre and default_storage.exists(nombre):
                    FotoTrabajo.objects.create(trabajo=trabajo, imagen=nombre)
                    fotos_ok += 1
            if fotos_ok < len(fotos):
                avisos.append(f'Se recuperaron {fotos_ok} de {len(fotos)} fotos (las demás ya no están en el servidor).')

            for mat in datos.get('materiales') or []:
                MaterialUsado.objects.create(
                    trabajo=trabajo, nombre=mat.get('nombre', ''), cantidad=mat.get('cantidad', '')
                )

            # Solo las que siguen sin trabajo (no se le quitan a otro trabajo).
            ids_cotizaciones = datos.get('cotizaciones') or []
            if ids_cotizaciones:
                revinculadas = Cotizacion.todos.filter(
                    pk__in=ids_cotizaciones, trabajo__isnull=True
                ).update(trabajo=trabajo)
                if revinculadas:
                    avisos.append(f'Se volvieron a vincular {revinculadas} cotización(es).')

            registro.restaurado_en = timezone.now()
            registro.save(update_fields=['restaurado_en'])

        trabajo.refresh_from_db()
        return Response({
            'trabajo_id': trabajo.id,
            'correlativo': trabajo.correlativo,
            'avisos': avisos,
        }, status=201)