"""
Autoriza a la app a usar el Google Drive de la empresa (se hace una sola vez).

Correrlo en un PC con navegador (no en el hosting):

    python manage.py conectar_google_drive --client-id XXX --client-secret YYY

Abre el navegador, se inicia sesión con la cuenta de Gmail de la empresa y se
acepta el permiso. Al final imprime las 3 líneas que hay que pegar en el .env
del servidor (api.araratchile.com).
"""
import http.server
import secrets
import urllib.parse
import urllib.request
import json
import webbrowser

from django.core.management.base import BaseCommand, CommandError

from core.google_drive import SCOPE, TOKEN_URL

AUTH_URL = 'https://accounts.google.com/o/oauth2/v2/auth'


class Command(BaseCommand):
    help = 'Conecta la app con el Google Drive de la empresa y muestra el refresh token para el .env.'

    def add_arguments(self, parser):
        parser.add_argument('--client-id', required=True)
        parser.add_argument('--client-secret', required=True)
        parser.add_argument('--puerto', type=int, default=8765)

    def handle(self, *args, **opciones):
        client_id = opciones['client_id'].strip()
        client_secret = opciones['client_secret'].strip()
        puerto = opciones['puerto']
        redirect_uri = f'http://localhost:{puerto}/'
        estado = secrets.token_urlsafe(16)
        resultado = {}

        class Receptor(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                params = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                if 'code' not in params and 'error' not in params:
                    self.send_response(404)
                    self.end_headers()
                    return
                resultado.update({k: v[0] for k, v in params.items()})
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.end_headers()
                self.wfile.write(
                    '<h2>Listo. Ya puedes cerrar esta pestaña y volver a la terminal.</h2>'.encode()
                )

            def log_message(self, *args):
                pass

        url = AUTH_URL + '?' + urllib.parse.urlencode({
            'client_id': client_id,
            'redirect_uri': redirect_uri,
            'response_type': 'code',
            'scope': SCOPE,
            'access_type': 'offline',
            'prompt': 'consent',  # fuerza a Google a entregar el refresh token
            'state': estado,
        })

        self.stdout.write('\nAbriendo el navegador. Inicia sesión con la cuenta de Gmail de la EMPRESA.')
        self.stdout.write(f'Si no se abre solo, copia este enlace en el navegador:\n\n{url}\n')
        webbrowser.open(url)

        servidor = http.server.HTTPServer(('localhost', puerto), Receptor)
        while not resultado:
            servidor.handle_request()
        servidor.server_close()

        if 'error' in resultado:
            raise CommandError(f"Google rechazó la autorización: {resultado['error']}")
        if resultado.get('state') != estado:
            raise CommandError('La respuesta no coincide con esta solicitud (state distinto). Vuelve a intentarlo.')

        datos = urllib.parse.urlencode({
            'code': resultado['code'],
            'client_id': client_id,
            'client_secret': client_secret,
            'redirect_uri': redirect_uri,
            'grant_type': 'authorization_code',
        }).encode()
        with urllib.request.urlopen(urllib.request.Request(TOKEN_URL, data=datos, method='POST'), timeout=30) as r:
            tokens = json.loads(r.read())

        refresh = tokens.get('refresh_token')
        if not refresh:
            raise CommandError(
                'Google no entregó refresh token. Quita el acceso de la app en '
                'https://myaccount.google.com/permissions y vuelve a correr el comando.'
            )

        self.stdout.write(self.style.SUCCESS('\nConexión lista. Agrega estas líneas al .env del servidor:\n'))
        self.stdout.write(f'GOOGLE_DRIVE_CLIENT_ID={client_id}')
        self.stdout.write(f'GOOGLE_DRIVE_CLIENT_SECRET={client_secret}')
        self.stdout.write(f'GOOGLE_DRIVE_REFRESH_TOKEN={refresh}\n')
        self.stdout.write('Guárdalas como una contraseña: dan acceso a los archivos que crea la app en ese Drive.')
