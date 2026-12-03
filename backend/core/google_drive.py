"""
Conexión con Google Drive para la bitácora de los proyectos de Fabricación.

Cómo funciona:
  - La app actúa con la cuenta de Gmail de la empresa, autorizada una sola vez
    con `python manage.py conectar_google_drive` (deja un refresh token que va
    al .env del servidor).
  - Los archivos NO pasan por el servidor: el backend abre una "sesión de
    subida" en Drive y el navegador sube el archivo directo a Google. Así los
    videos pesados no cargan el hosting ni chocan con sus límites de tiempo.
  - Cada proyecto tiene su carpeta dentro de una carpeta raíz. Cada archivo se
    comparte como "cualquiera con el enlace" para poder mostrarlo dentro de la
    app; la carpeta en sí queda privada (solo la cuenta de la empresa).

Variables de entorno:
  GOOGLE_DRIVE_CLIENT_ID, GOOGLE_DRIVE_CLIENT_SECRET, GOOGLE_DRIVE_REFRESH_TOKEN
  GOOGLE_DRIVE_CARPETA_RAIZ (opcional: id de la carpeta raíz; si no está, se
  busca o crea una carpeta llamada NOMBRE_CARPETA_RAIZ en "Mi unidad").

Se usa solo la librería estándar (urllib) para no sumar dependencias.
"""
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

TOKEN_URL = 'https://oauth2.googleapis.com/token'
API_URL = 'https://www.googleapis.com/drive/v3'
UPLOAD_URL = 'https://www.googleapis.com/upload/drive/v3/files'
# drive.file: la app solo ve y toca los archivos que ella misma creó.
# Es un permiso "no sensible": Google no exige verificar la app.
SCOPE = 'https://www.googleapis.com/auth/drive.file'
MIME_CARPETA = 'application/vnd.google-apps.folder'
NOMBRE_CARPETA_RAIZ = 'Ararat - Proyectos de Fabricación'
TIMEOUT = 30

_lock = threading.Lock()
_token = {'valor': None, 'expira': 0}
_carpeta_raiz = {'id': None}


class DriveError(Exception):
    """Error al hablar con Google Drive (sin configurar, sin red, rechazo de Google...)."""


def _env(nombre):
    return os.environ.get(nombre, '').strip()


def configurado():
    return all(_env(v) for v in (
        'GOOGLE_DRIVE_CLIENT_ID', 'GOOGLE_DRIVE_CLIENT_SECRET', 'GOOGLE_DRIVE_REFRESH_TOKEN'
    ))


def _abrir(req):
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            cuerpo = resp.read()
            return resp, (json.loads(cuerpo) if cuerpo else {})
    except urllib.error.HTTPError as e:
        detalle = e.read().decode('utf-8', 'replace')[:500]
        raise DriveError(f'Google Drive respondió {e.code}: {detalle}') from e
    except urllib.error.URLError as e:
        raise DriveError(f'No se pudo conectar con Google Drive: {e.reason}') from e


def _access_token():
    if not configurado():
        raise DriveError('Google Drive no está configurado en el servidor.')
    with _lock:
        if _token['valor'] and time.time() < _token['expira'] - 60:
            return _token['valor']
        datos = urllib.parse.urlencode({
            'client_id': _env('GOOGLE_DRIVE_CLIENT_ID'),
            'client_secret': _env('GOOGLE_DRIVE_CLIENT_SECRET'),
            'refresh_token': _env('GOOGLE_DRIVE_REFRESH_TOKEN'),
            'grant_type': 'refresh_token',
        }).encode()
        _, respuesta = _abrir(urllib.request.Request(TOKEN_URL, data=datos, method='POST'))
        _token['valor'] = respuesta['access_token']
        _token['expira'] = time.time() + int(respuesta.get('expires_in', 3600))
        return _token['valor']


def _api(metodo, url, cuerpo=None, headers=None):
    encabezados = {'Authorization': f'Bearer {_access_token()}'}
    data = None
    if cuerpo is not None:
        data = json.dumps(cuerpo).encode()
        encabezados['Content-Type'] = 'application/json; charset=UTF-8'
    encabezados.update(headers or {})
    return _abrir(urllib.request.Request(url, data=data, headers=encabezados, method=metodo))


def _escapar_q(texto):
    return texto.replace('\\', '\\\\').replace("'", "\\'")


def crear_carpeta(nombre, padre_id=None):
    cuerpo = {'name': nombre[:250], 'mimeType': MIME_CARPETA}
    if padre_id:
        cuerpo['parents'] = [padre_id]
    _, carpeta = _api('POST', f'{API_URL}/files?fields=id', cuerpo)
    return carpeta['id']


def carpeta_raiz():
    """Id de la carpeta que agrupa todos los proyectos (se crea si no existe)."""
    configurada = _env('GOOGLE_DRIVE_CARPETA_RAIZ')
    if configurada:
        return configurada
    if _carpeta_raiz['id']:
        return _carpeta_raiz['id']
    q = (f"name = '{_escapar_q(NOMBRE_CARPETA_RAIZ)}' and mimeType = '{MIME_CARPETA}' "
         f"and 'root' in parents and trashed = false")
    _, res = _api('GET', f'{API_URL}/files?' + urllib.parse.urlencode({
        'q': q, 'fields': 'files(id)', 'pageSize': 1, 'spaces': 'drive',
    }))
    encontradas = res.get('files') or []
    _carpeta_raiz['id'] = encontradas[0]['id'] if encontradas else crear_carpeta(NOMBRE_CARPETA_RAIZ)
    return _carpeta_raiz['id']


def iniciar_subida(nombre, mime_type, tamano, carpeta_id, origin):
    """
    Abre una sesión de subida reanudable y devuelve la URL a la que el
    navegador hace PUT con el archivo. El header Origin es el de la app: con
    él Google acepta (CORS) la subida directa desde el navegador.
    """
    encabezados = {'X-Upload-Content-Type': mime_type or 'application/octet-stream'}
    if tamano:
        encabezados['X-Upload-Content-Length'] = str(int(tamano))
    if origin:
        encabezados['Origin'] = origin
    resp, _ = _api(
        'POST',
        f'{UPLOAD_URL}?uploadType=resumable&fields=id,name,mimeType,size,parents',
        {'name': nombre[:250], 'parents': [carpeta_id]},
        encabezados,
    )
    url = resp.headers.get('Location')
    if not url:
        raise DriveError('Google Drive no entregó la URL de subida.')
    return url


def obtener_archivo(drive_id):
    _, archivo = _api(
        'GET',
        f'{API_URL}/files/{urllib.parse.quote(drive_id)}?fields=id,name,mimeType,size,parents,trashed',
    )
    return archivo


def compartir_con_enlace(drive_id):
    """Cualquiera con el enlace puede ver (no editar) el archivo."""
    _api(
        'POST',
        f'{API_URL}/files/{urllib.parse.quote(drive_id)}/permissions?fields=id',
        {'role': 'reader', 'type': 'anyone'},
    )


def enviar_a_papelera(drive_id):
    """Lo manda a la papelera de Drive (se puede recuperar durante 30 días)."""
    _api('PATCH', f'{API_URL}/files/{urllib.parse.quote(drive_id)}?fields=id', {'trashed': True})


def url_carpeta(carpeta_id):
    return f'https://drive.google.com/drive/folders/{carpeta_id}' if carpeta_id else None
