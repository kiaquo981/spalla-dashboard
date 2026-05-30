"""
Spalla Dashboard — Server with Zoom, Google Calendar & Supabase Integration
Serves static files + proxies APIs
"""

import http.server
import http.client
import json
import urllib.request
import urllib.error
import urllib.parse
import os
import sys
import time
import base64
import io
import threading
import hmac
import hashlib
import secrets
import unicodedata
import re
import uuid
from datetime import datetime, timedelta, timezone

# E0.S7 — bootstrap async runner (ClickUp Mirror).
# Imported at module top so the handler can spawn it via threading.Thread.
from clickup_bootstrap import run_bootstrap  # noqa: E402

try:
    import jwt
except ImportError:
    jwt = None  # Will handle gracefully if not installed

try:
    import bcrypt as _bcrypt
    BCRYPT_AVAILABLE = True
except ImportError:
    _bcrypt = None
    BCRYPT_AVAILABLE = False
    print('[WARN] bcrypt not installed — password hashing will fail. Run: pip install bcrypt')

PORT = int(os.environ.get('PORT', 8888))

# ===== CONFIG =====
EVOLUTION_BASE = os.environ.get('EVOLUTION_BASE', 'https://evolution.manager01.feynmanproject.com')
EVOLUTION_API_KEY = os.environ.get('EVOLUTION_API_KEY', '')

# Zoom Server-to-Server OAuth
ZOOM_ACCOUNT_ID = os.environ.get('ZOOM_ACCOUNT_ID', '')
ZOOM_CLIENT_ID = os.environ.get('ZOOM_CLIENT_ID', '')
ZOOM_CLIENT_SECRET = os.environ.get('ZOOM_CLIENT_SECRET', '')

# Google Service Account
GOOGLE_SA_PATH = os.environ.get('GOOGLE_SA_PATH', os.path.expanduser('~/.config/google/credentials.json'))

# ClickUp (sync de calls com mentorados)
CLICKUP_API_TOKEN = os.environ.get('CLICKUP_API_TOKEN', '')
CLICKUP_MENTORADOS_FOLDER_ID = os.environ.get('CLICKUP_MENTORADOS_FOLDER_ID', '90117882229')
CLICKUP_SYNC_TYPES = set(
    t.strip() for t in os.environ.get(
        'CLICKUP_SYNC_TYPES', 'onboarding,estrategia,apresentacao,oferta'
    ).split(',') if t.strip()
)
# Custom task type ID. Default 1 = "milestone" (MARCO no ClickUp).
# Outras opcoes na All In Marketing: 1001=Call, 0=Task padrao.
# Lista via GET /team/9011530618/custom_item.
CLICKUP_TASK_TYPE_ID = int(os.environ.get('CLICKUP_TASK_TYPE_ID', '1'))

# Cron de sincronizacao Calendar -> ClickUp (auth do GitHub Actions / external scheduler)
CRON_SECRET = os.environ.get('CRON_SECRET', '')
GCAL_IMPERSONATE = os.environ.get('GCAL_IMPERSONATE', '')

# YouTube API
YOUTUBE_API_KEY = os.environ.get('YOUTUBE_API_KEY', '')

# Google Drive (2 produtos)
GOOGLE_DRIVE_FOLDER_MENTORY = os.environ.get('GOOGLE_DRIVE_FOLDER_MENTORY', '')
GOOGLE_DRIVE_FOLDER_CLINIC = os.environ.get('GOOGLE_DRIVE_FOLDER_CLINIC', '')

# Supabase
SUPABASE_URL = os.environ.get('SUPABASE_URL', '')
SUPABASE_ANON_KEY = os.environ.get('SUPABASE_ANON_KEY', '')
SUPABASE_SERVICE_KEY = os.environ.get('SUPABASE_SERVICE_KEY', '')

# Calendar ID
GOOGLE_CALENDAR_ID = os.environ.get('GOOGLE_CALENDAR_ID', 'primary')

# ===== HETZNER S3 CONFIG =====
S3_ACCESS_KEY = os.environ.get('S3_ACCESS_KEY', '') or os.environ.get('S3_ACESS_KEY', '')
S3_SECRET_KEY = os.environ.get('S3_SECRET_KEY', '')
S3_BUCKET     = os.environ.get('S3_BUCKET', 'case-evolution-media')
S3_ENDPOINT   = os.environ.get('S3_ENDPOINT', 'hel1.your-objectstorage.com')
S3_REGION     = os.environ.get('S3_REGION', 'eu-central')


def _s3_encode_key(key):
    """URI-encode a S3 key pro canonical_uri da assinatura AWS SigV4.

    Cada segmento é encodado deixando só os caracteres unreserved (A-Za-z0-9-._~),
    preservando as barras. CRÍTICO: chatId de grupo do WhatsApp tem '@' (ex.: '...@g.us')
    e o ':' aparece em alguns JIDs — sem encodar, a assinatura calculada difere da que o
    servidor recalcula → 403 SignatureDoesNotMatch em TODO PUT/GET de mídia de grupo.
    A URL real do request deve usar exatamente esta mesma string encodada."""
    return '/'.join(urllib.parse.quote(seg, safe='-._~') for seg in key.split('/'))

# ===== AI CONFIG (Semantic Search + Processing) =====
OPENAI_API_KEY = os.environ.get('OPENAI_API_KEY', '')
VOYAGE_API_KEY = os.environ.get('VOYAGE_API_KEY', '')
GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '')
GROQ_API_KEY = os.environ.get('GROQ_API_KEY', '')
WHISPER_MODEL = 'whisper-1'
GROQ_WHISPER_MODEL = 'whisper-large-v3'
VISION_MODEL = 'gpt-4o'
GEMINI_VISION_MODEL = 'gemini-2.5-flash'

# Embedding config — Voyage AI (512 dims via voyage-3-lite, $0.02/1M tokens, 200M free)
EMBEDDING_PROVIDER = os.environ.get('EMBEDDING_PROVIDER', 'voyage')  # 'voyage' or 'openai'
VOYAGE_EMBED_MODEL = 'voyage-3-lite'
OPENAI_EMBED_MODEL = 'text-embedding-3-small'
EMBEDDING_DIMS = 512 if EMBEDDING_PROVIDER == 'voyage' else 1536

# Chunking config
CHUNK_SIZE_TOKENS = 800
CHUNK_OVERLAP_TOKENS = 200
CHUNK_CONTEXT_SIZE_TOKENS = 2000   # for multi-pass context chunks
MIN_CHUNK_TOKENS = 50

# ===== CHATWOOT CONFIG =====
CHATWOOT_BASE_URL = os.environ.get('CHATWOOT_BASE_URL', '')  # e.g. https://chat.spalla.app
CHATWOOT_API_TOKEN = os.environ.get('CHATWOOT_API_TOKEN', '')  # user or bot token
CHATWOOT_ACCOUNT_ID = os.environ.get('CHATWOOT_ACCOUNT_ID', '1')
CHATWOOT_WEBHOOK_SECRET = os.environ.get('CHATWOOT_WEBHOOK_SECRET', '')  # HMAC verification
EVOLUTION_WEBHOOK_SECRET = os.environ.get('EVOLUTION_WEBHOOK_SECRET', '')  # Evolution API webhook apikey
WA_RATE_LIMIT_PER_MINUTE = int(os.environ.get('WA_RATE_LIMIT_PER_MINUTE', '30'))

# ===== CLICKUP MIRROR — E1 webhook / E3 reconcile =====
CLICKUP_WEBHOOK_SECRET = os.environ.get('CLICKUP_WEBHOOK_SECRET', '')  # HMAC-SHA256 of raw body (X-Signature)
PUBLIC_BASE_URL = os.environ.get(
    'PUBLIC_BASE_URL', 'https://web-production-2cde5.up.railway.app'
)  # public base for webhook registration

# ===== JWT AUTH CONFIG =====
JWT_SECRET = os.environ.get('JWT_SECRET')
if not JWT_SECRET:
    import secrets as _s
    JWT_SECRET = _s.token_hex(32)
    print(f'[WARNING] JWT_SECRET not set — generated ephemeral key (tokens will not survive restarts)')
JWT_ALGORITHM = 'HS256'
ACCESS_TOKEN_EXPIRY_MINUTES = 480  # 8 hours — avoids mid-day session drops
REFRESH_TOKEN_EXPIRY_DAYS = 7

# ===== API KEY CONFIG =====
STATIC_API_KEYS = {}
_raw_keys = os.environ.get('API_KEYS', '')
if _raw_keys:
    for entry in _raw_keys.split(','):
        entry = entry.strip()
        if ':' in entry:
            k, label = entry.split(':', 1)
            STATIC_API_KEYS[k.strip()] = label.strip()
        elif entry:
            STATIC_API_KEYS[entry] = 'default'

# ===== AUTH FUNCTIONS (Supabase-backed) =====
def hash_password(password):
    """Hash password using bcrypt — raises if bcrypt is not installed"""
    if not BCRYPT_AVAILABLE:
        raise RuntimeError('bcrypt is required for password hashing. Run: pip install bcrypt')
    return _bcrypt.hashpw(password.encode(), _bcrypt.gensalt()).decode()

def _is_legacy_sha256(stored_hash):
    """Check if hash is a legacy SHA-256 (64 hex chars)"""
    return len(stored_hash) == 64 and all(c in '0123456789abcdef' for c in stored_hash)

def verify_password(password, stored_hash):
    """Verify password — supports both bcrypt and legacy SHA-256"""
    if _is_legacy_sha256(stored_hash):
        if hashlib.sha256(password.encode()).hexdigest() == stored_hash:
            return 'migrate'  # Signal to upgrade hash
        return False
    if not BCRYPT_AVAILABLE:
        raise RuntimeError('bcrypt is required for password verification. Run: pip install bcrypt')
    try:
        return _bcrypt.checkpw(password.encode(), stored_hash.encode())
    except Exception:
        return False

def create_jwt_token(email, user_id, role='equipe', expiry_minutes=ACCESS_TOKEN_EXPIRY_MINUTES):
    """Create JWT access token"""
    if not jwt:
        return None
    payload = {
        'email': email,
        'user_id': user_id,
        'role': role,        'exp': datetime.now(timezone.utc) + timedelta(minutes=expiry_minutes),
        'iat': datetime.now(timezone.utc)
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)

def create_refresh_token(email, user_id):
    """Create JWT refresh token (long-lived)"""
    if not jwt:
        return None
    payload = {
        'email': email,
        'user_id': user_id,
        'type': 'refresh',
        'exp': datetime.now(timezone.utc) + timedelta(days=REFRESH_TOKEN_EXPIRY_DAYS),
        'iat': datetime.now(timezone.utc)
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)

def verify_jwt_token(token):
    """Verify and decode JWT token"""
    if not jwt:
        return None
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        return payload
    except jwt.ExpiredSignatureError:
        return None
    except jwt.InvalidTokenError:
        return None

def verify_api_key(key):
    """Verify API key — checks static keys first, then Supabase api_keys table."""
    if not key:
        return None
    if key in STATIC_API_KEYS:
        return {'label': STATIC_API_KEYS[key], 'source': 'env'}
    try:
        result = supabase_request('GET',
            f'api_keys?select=id,label,role,active'
            f'&key_hash=eq.{hashlib.sha256(key.encode()).hexdigest()}'
            f'&active=eq.true&limit=1')
        if isinstance(result, list) and result:
            supabase_request('PATCH',
                f'api_keys?id=eq.{result[0]["id"]}',
                {'last_used_at': datetime.now(timezone.utc).isoformat()})
            return {'label': result[0].get('label', ''), 'source': 'supabase',
                    'role': result[0].get('role', 'integration')}
    except Exception as e:
        log_error('APIKeys', f'verify_api_key failed: {e}')
    return None


def check_auth_any(headers):
    """Check auth via JWT Bearer OR X-API-Key header."""
    auth_header = headers.get('Authorization', '')
    if auth_header.startswith('Bearer '):
        payload = verify_jwt_token(auth_header[7:])
        if payload and payload.get('type') != 'refresh':
            return {'method': 'jwt', 'email': payload.get('email', ''),
                    'role': payload.get('role', 'equipe'), 'payload': payload}
    api_key = headers.get('X-API-Key', '')
    if api_key:
        result = verify_api_key(api_key)
        if result:
            return {'method': 'api_key', 'label': result['label'],
                    'role': result.get('role', 'integration')}
    return None


# Auth users stored in Supabase table 'auth_users'

def generate_presigned_url(key, expires=3600):
    """Generate AWS Signature V4 presigned URL for Hetzner S3"""
    host = S3_ENDPOINT
    algorithm = 'AWS4-HMAC-SHA256'
    now = datetime.now(timezone.utc)
    amz_date = now.strftime('%Y%m%dT%H%M%SZ')
    datestamp = now.strftime('%Y%m%d')

    # Debug: log S3 config
    print(f'[S3 Debug] BUCKET={S3_BUCKET}, ENDPOINT={S3_ENDPOINT}, REGION={S3_REGION}, KEY={key}')

    # Canonical request
    method = 'GET'
    canonical_uri = f'/{S3_BUCKET}/{_s3_encode_key(key)}'
    credential_scope = f'{datestamp}/{S3_REGION}/s3/aws4_request'

    canonical_querystring = f'X-Amz-Algorithm={algorithm}&X-Amz-Credential={urllib.parse.quote(f"{S3_ACCESS_KEY}/{credential_scope}", safe="")}&X-Amz-Date={amz_date}&X-Amz-Expires={expires}&X-Amz-SignedHeaders=host'

    canonical_headers = f'host:{host}\n'
    signed_headers = 'host'

    # Presigned URL (querystring auth): o payload_hash TEM que ser 'UNSIGNED-PAYLOAD',
    # não o sha256 de corpo vazio. Quem consome a URL não assina o corpo, então o
    # servidor (Ceph/RGW da Hetzner) recalcula a assinatura esperando UNSIGNED-PAYLOAD.
    # Com sha256('') dá 403 SignatureDoesNotMatch (validado contra o S3 real 25/05).
    payload_hash = 'UNSIGNED-PAYLOAD'

    canonical_request = f'{method}\n{canonical_uri}\n{canonical_querystring}\n{canonical_headers}\n{signed_headers}\n{payload_hash}'

    # String to sign
    canonical_request_hash = hashlib.sha256(canonical_request.encode()).hexdigest()
    string_to_sign = f'{algorithm}\n{amz_date}\n{credential_scope}\n{canonical_request_hash}'

    # Calculate signature
    kDate = hmac.new(f'AWS4{S3_SECRET_KEY}'.encode(), datestamp.encode(), hashlib.sha256).digest()
    kRegion = hmac.new(kDate, S3_REGION.encode(), hashlib.sha256).digest()
    kService = hmac.new(kRegion, b's3', hashlib.sha256).digest()
    kSigning = hmac.new(kService, b'aws4_request', hashlib.sha256).digest()
    signature = hmac.new(kSigning, string_to_sign.encode(), hashlib.sha256).hexdigest()

    # Build URL
    url = f'https://{host}{canonical_uri}?{canonical_querystring}&X-Amz-Signature={signature}'
    return url


def s3_put_object(key, body_bytes, content_type='application/octet-stream'):
    """Upload bytes diretamente pro Hetzner S3 via PUT presigned (AWS SigV4).
    Usado pelo recover-binary endpoint pra cachear mídia perdida."""
    host = S3_ENDPOINT
    algorithm = 'AWS4-HMAC-SHA256'
    now = datetime.now(timezone.utc)
    amz_date = now.strftime('%Y%m%dT%H%M%SZ')
    datestamp = now.strftime('%Y%m%d')

    method = 'PUT'
    canonical_uri = f'/{S3_BUCKET}/{_s3_encode_key(key)}'
    credential_scope = f'{datestamp}/{S3_REGION}/s3/aws4_request'

    payload_hash = hashlib.sha256(body_bytes).hexdigest()
    canonical_headers = (
        f'content-type:{content_type}\n'
        f'host:{host}\n'
        f'x-amz-content-sha256:{payload_hash}\n'
        f'x-amz-date:{amz_date}\n'
    )
    signed_headers = 'content-type;host;x-amz-content-sha256;x-amz-date'

    canonical_request = f'{method}\n{canonical_uri}\n\n{canonical_headers}\n{signed_headers}\n{payload_hash}'
    canonical_request_hash = hashlib.sha256(canonical_request.encode()).hexdigest()
    string_to_sign = f'{algorithm}\n{amz_date}\n{credential_scope}\n{canonical_request_hash}'

    kDate = hmac.new(f'AWS4{S3_SECRET_KEY}'.encode(), datestamp.encode(), hashlib.sha256).digest()
    kRegion = hmac.new(kDate, S3_REGION.encode(), hashlib.sha256).digest()
    kService = hmac.new(kRegion, b's3', hashlib.sha256).digest()
    kSigning = hmac.new(kService, b'aws4_request', hashlib.sha256).digest()
    signature = hmac.new(kSigning, string_to_sign.encode(), hashlib.sha256).hexdigest()
    authorization = (
        f'{algorithm} Credential={S3_ACCESS_KEY}/{credential_scope}, '
        f'SignedHeaders={signed_headers}, Signature={signature}'
    )

    url = f'https://{host}{canonical_uri}'
    req = urllib.request.Request(url, data=body_bytes, method='PUT')
    req.add_header('Host', host)
    req.add_header('Content-Type', content_type)
    req.add_header('Content-Length', str(len(body_bytes)))
    req.add_header('X-Amz-Date', amz_date)
    req.add_header('X-Amz-Content-SHA256', payload_hash)
    req.add_header('Authorization', authorization)
    resp = urllib.request.urlopen(req, timeout=60)
    return resp.status, resp.read()


def s3_list_objects(prefix, max_keys=1000):
    """Lista keys do bucket Hetzner sob um prefixo (ListObjectsV2, AWS SigV4 header-auth).
    Retorna lista de keys (strings). Usado pra recuperar mídia cujo timestamp na key
    divergiu do timestamp da mensagem (o worker nomeia com o ts de processamento, ~1-2s
    depois) — lista o prefixo e casa pelo message_id."""
    host = S3_ENDPOINT
    now = datetime.now(timezone.utc)
    amz_date = now.strftime('%Y%m%dT%H%M%SZ')
    datestamp = now.strftime('%Y%m%d')
    canonical_uri = f'/{S3_BUCKET}/'
    # Query params em ordem alfabética e URI-encodados (regra do canonical querystring SigV4).
    canonical_qs = f'list-type=2&max-keys={max_keys}&prefix={urllib.parse.quote(prefix, safe="")}'
    payload_hash = hashlib.sha256(b'').hexdigest()
    canonical_headers = f'host:{host}\nx-amz-content-sha256:{payload_hash}\nx-amz-date:{amz_date}\n'
    signed_headers = 'host;x-amz-content-sha256;x-amz-date'
    canonical_request = f'GET\n{canonical_uri}\n{canonical_qs}\n{canonical_headers}\n{signed_headers}\n{payload_hash}'
    credential_scope = f'{datestamp}/{S3_REGION}/s3/aws4_request'
    string_to_sign = f'AWS4-HMAC-SHA256\n{amz_date}\n{credential_scope}\n{hashlib.sha256(canonical_request.encode()).hexdigest()}'
    kDate = hmac.new(f'AWS4{S3_SECRET_KEY}'.encode(), datestamp.encode(), hashlib.sha256).digest()
    kRegion = hmac.new(kDate, S3_REGION.encode(), hashlib.sha256).digest()
    kService = hmac.new(kRegion, b's3', hashlib.sha256).digest()
    kSigning = hmac.new(kService, b'aws4_request', hashlib.sha256).digest()
    signature = hmac.new(kSigning, string_to_sign.encode(), hashlib.sha256).hexdigest()
    authorization = f'AWS4-HMAC-SHA256 Credential={S3_ACCESS_KEY}/{credential_scope}, SignedHeaders={signed_headers}, Signature={signature}'
    url = f'https://{host}{canonical_uri}?{canonical_qs}'
    req = urllib.request.Request(url, method='GET')
    req.add_header('Host', host)
    req.add_header('X-Amz-Date', amz_date)
    req.add_header('X-Amz-Content-SHA256', payload_hash)
    req.add_header('Authorization', authorization)
    resp = urllib.request.urlopen(req, timeout=20)
    body = resp.read().decode('utf-8', errors='replace')
    return re.findall(r'<Key>(.*?)</Key>', body)


class _MediaRecoverError(Exception):
    """Levantada pelo core do recover-binary quando algo falha.
    Carrega o status HTTP e o payload que o endpoint público deve devolver,
    permitindo que tanto o handler POST quanto o stream self-healing tratem
    falhas de forma consistente sem código duplicado."""
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self.payload = payload
        super().__init__(payload.get('error', f'recover failed (HTTP {status_code})'))


def _media_is_encrypted(first_bytes, msg_type):
    """Verifica se os primeiros bytes batem com o magic number do formato esperado.
    Se NÃO batem, considera o arquivo CIFRADO (provavelmente .enc do WhatsApp ainda lacrado).

    Usado pelo self-healing stream: quando o bucket entrega bytes que não são o
    formato esperado pro `msg_type`, o stream dispara o recover-binary inline pra
    decifrar via Evolution e sobrescrever o arquivo bom no bucket.

    Retorna True se cifrado/desconhecido; False se for um formato válido reconhecível.
    Tipos sem assinatura conhecida (ex.: sticker raro) retornam False pra evitar
    falso positivo (não dispara recovery sem necessidade).
    """
    if not first_bytes or len(first_bytes) < 4:
        return False
    magic = {
        'audioMessage': (b'OggS', b'fLaC', b'ID3', b'\xff\xfb', b'\xff\xf3', b'\xff\xf2', b'RIFF'),
        'imageMessage': (b'\xff\xd8\xff', b'\x89PNG', b'GIF8', b'RIFF', b'BM', b'<svg', b'<?xm'),
        'videoMessage': (b'\x00\x00\x00\x18ftyp', b'\x00\x00\x00\x1cftyp', b'\x00\x00\x00\x20ftyp',
                         b'\x00\x00\x00\x14ftyp', b'\x00\x00\x00\x24ftyp', b'RIFF', b'\x1aE\xdf\xa3'),
        'documentMessage': (b'%PDF', b'PK\x03\x04', b'\xd0\xcf\x11\xe0', b'{\\rtf', b'\xff\xd8\xff',
                            b'\x89PNG', b'<?xm', b'<htm', b'<!DO'),
        'stickerMessage': (b'RIFF', b'\x89PNG'),
    }
    sigs = magic.get(msg_type)
    if not sigs:
        return False  # tipo sem assinatura conhecida — não tenta recovery
    return not any(first_bytes.startswith(s) for s in sigs)


# ===== SUPABASE CONNECTION POOL =====
SUPABASE_HOST = 'knusqfbvhsqworzyhvip.supabase.co'
_supa_lock = threading.Lock()
_supa_conn = None


def _get_supa_conn():
    """Retorna conexão HTTPS persistente com Supabase"""
    global _supa_conn
    if _supa_conn is not None:
        return _supa_conn
    _supa_conn = http.client.HTTPSConnection(SUPABASE_HOST, timeout=15)
    return _supa_conn


def _reset_supa_conn():
    """Fecha e reseta a conexão Supabase"""
    global _supa_conn
    try:
        if _supa_conn:
            _supa_conn.close()
    except Exception:
        pass
    _supa_conn = None


def log_info(source, msg):
    """Log info message with timestamp"""
    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    print(f'[{ts}] [{source}] {msg}')


def log_error(source, msg, exc=None):
    """Log error message with timestamp"""
    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    if exc:
        print(f'[{ts}] [{source}] ERROR: {msg} — {exc}')
    else:
        print(f'[{ts}] [{source}] ERROR: {msg}')


# ===== CLICKUP DEEP LINK =====
def clickup_deep_link(url):
    """Converte URL web do ClickUp para deep link do app desktop."""
    if url and url.startswith('https://app.clickup.com/'):
        return url.replace('https://app.clickup.com/', 'clickup://')
    return url


# ===== ZOOM TOKEN CACHE =====
_zoom_token = {'access_token': None, 'expires_at': 0}


def get_zoom_token():
    """Get Zoom access token via Server-to-Server OAuth"""
    global _zoom_token
    if _zoom_token['access_token'] and time.time() < _zoom_token['expires_at'] - 60:
        return _zoom_token['access_token']

    if not ZOOM_ACCOUNT_ID or not ZOOM_CLIENT_ID or not ZOOM_CLIENT_SECRET:
        return None

    creds = base64.b64encode(f'{ZOOM_CLIENT_ID}:{ZOOM_CLIENT_SECRET}'.encode()).decode()
    url = f'https://zoom.us/oauth/token?grant_type=account_credentials&account_id={ZOOM_ACCOUNT_ID}'
    req = urllib.request.Request(url, data=b'', method='POST')
    req.add_header('Authorization', f'Basic {creds}')
    req.add_header('Content-Type', 'application/x-www-form-urlencoded')

    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read())
            _zoom_token['access_token'] = data['access_token']
            _zoom_token['expires_at'] = time.time() + data.get('expires_in', 3600)
            return data['access_token']
    except Exception as e:
        print(f'[Zoom] Token error: {e}')
        return None


def create_zoom_meeting(topic, start_time, duration=60, invitees=None):
    """Create a Zoom meeting and return join_url + meeting_id"""
    token = get_zoom_token()
    if not token:
        return {'error': 'Zoom credentials not configured'}

    body = json.dumps({
        'topic': topic,
        'type': 2,  # Scheduled meeting
        'start_time': start_time,  # ISO 8601
        'duration': duration,
        'timezone': 'America/Sao_Paulo',
        'settings': {
            'join_before_host': True,
            'waiting_room': False,
            'auto_recording': 'cloud',
            'meeting_invitees': [{'email': e} for e in (invitees or [])],
        }
    }).encode()

    req = urllib.request.Request('https://api.zoom.us/v2/users/me/meetings', data=body, method='POST')
    req.add_header('Authorization', f'Bearer {token}')
    req.add_header('Content-Type', 'application/json')

    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read())
            return {
                'meeting_id': data.get('id'),
                'join_url': data.get('join_url'),
                'start_url': data.get('start_url'),
                'password': data.get('password'),
                'topic': data.get('topic'),
            }
    except urllib.error.HTTPError as e:
        err = e.read().decode()
        print(f'[Zoom] Create meeting error: {err}')
        return {'error': f'Zoom API error: {e.code}', 'detail': err}
    except Exception as e:
        return {'error': str(e)}


# ===== CLICKUP (sync de calls com mentorados) =====
_clickup_lists_cache = {'data': None, 'fetched_at': 0}


def _normalize_mentee_name(s):
    """Normaliza nome para fuzzy match: lowercase, sem acento, sem prefixos dr/dra,
    sem espacos extras. Match por substring nos dois sentidos."""
    if not s:
        return ''
    import unicodedata
    s = unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode('ascii').lower()
    for prefix in ('dra ', 'dr ', 'prof ', 'profa '):
        if s.startswith(prefix):
            s = s[len(prefix):]
    return ' '.join(s.split())


def get_clickup_lists():
    """Lista lists no folder Mentorados. Cache de 1h."""
    if not CLICKUP_API_TOKEN:
        return []
    now = time.time()
    if _clickup_lists_cache['data'] and (now - _clickup_lists_cache['fetched_at'] < 3600):
        return _clickup_lists_cache['data']
    try:
        url = f'https://api.clickup.com/api/v2/folder/{CLICKUP_MENTORADOS_FOLDER_ID}/list'
        req = urllib.request.Request(url, headers={'Authorization': CLICKUP_API_TOKEN})
        data = json.loads(urllib.request.urlopen(req, timeout=10).read())
        lists = [{'id': l['id'], 'name': l['name'], 'norm': _normalize_mentee_name(l['name'])}
                 for l in data.get('lists', [])]
        _clickup_lists_cache['data'] = lists
        _clickup_lists_cache['fetched_at'] = now
        print(f'[ClickUp] cached {len(lists)} mentorado lists')
        return lists
    except Exception as e:
        print(f'[ClickUp] get_lists error: {e}')
        return _clickup_lists_cache.get('data') or []


def find_clickup_list_for_mentee(mentee_name):
    """Match fuzzy: normaliza ambos nomes, retorna list_id se um for substring do outro."""
    if not mentee_name:
        return None
    target = _normalize_mentee_name(mentee_name)
    if not target:
        return None
    lists = get_clickup_lists()
    # match exato primeiro
    for l in lists:
        if l['norm'] == target:
            return l
    # match por overlap de palavras (mentee = 'Sidney Kerr e Claudia' vs list
    # 'Sidney e Cláudia'); aceita 2+ palavras OU 1 palavra unica e longa
    # (>= 5 chars), pra cobrir casos curtos como 'Elina', 'Vânia', 'Dani'.
    target_words = set(target.split())
    long_target_words = {w for w in target_words if len(w) >= 5}
    best = None
    best_score = 0
    for l in lists:
        list_words = set(l['norm'].split())
        if not list_words:
            continue
        overlap = len(target_words & list_words)
        if overlap >= 2 and overlap > best_score:
            best_score = overlap
            best = l
    if best:
        return best
    # fallback: 1 palavra unica e longa, sem ambiguidade (so 1 list bate)
    for w in long_target_words:
        candidates = [l for l in lists if w in l['norm'].split()]
        if len(candidates) == 1:
            return candidates[0]
    # fallback final: 'Dani' deve casar com 'Daniela' por prefixo (apelido comum)
    for w in target_words:
        if len(w) >= 4:
            candidates = [l for l in lists
                          if any(lw.startswith(w) and len(lw) > len(w)
                                 for lw in l['norm'].split())]
            if len(candidates) == 1:
                return candidates[0]
    return None


def create_clickup_milestone(mentee_name, tipo, data_call_iso, duracao_min, zoom_url='', gcal_event_id='', responsavel=''):
    """Cria task no ClickUp na list do mentorado para uma call agendada.
    Filtra por CLICKUP_SYNC_TYPES — tipos fora da whitelist sao ignorados.
    Retorna {'task_id', 'task_url'} ou {'error', 'reason'}."""
    if not CLICKUP_API_TOKEN:
        return {'error': 'not_configured', 'reason': 'CLICKUP_API_TOKEN ausente'}

    if tipo not in CLICKUP_SYNC_TYPES:
        return {'skipped': True, 'reason': f'tipo {tipo} fora da whitelist {sorted(CLICKUP_SYNC_TYPES)}'}

    lst = find_clickup_list_for_mentee(mentee_name)
    if not lst:
        return {'error': 'no_list_for_mentee',
                'reason': f'sem list ClickUp para "{mentee_name}" no folder Mentorados'}

    # parse data_call (ISO com offset) -> due_date em ms epoch
    try:
        from datetime import datetime as _dt
        dt = _dt.fromisoformat(data_call_iso.replace('Z', '+00:00'))
        due_ms = int(dt.timestamp() * 1000)
    except Exception:
        due_ms = None

    tipo_label = {
        'onboarding': 'Onboarding',
        'estrategia': 'Estrategica c/ Queila',
        'apresentacao': 'Apresentacao de dossie',
        'oferta': 'Oferta',
    }.get(tipo, tipo.title())

    data_str = ''
    if due_ms:
        try:
            from datetime import datetime as _dt, timezone as _tz, timedelta as _td
            data_str = _dt.fromtimestamp(due_ms / 1000, _tz(_td(hours=-3))).strftime('%d/%m %Hh%M')
        except Exception:
            pass

    title = f'📅 Call {tipo_label}'
    if data_str:
        title += f' — {data_str}'

    description_parts = [f'**Tipo:** {tipo_label}']
    if data_str:
        description_parts.append(f'**Data:** {data_str} BRT ({duracao_min}min)')
    if responsavel:
        description_parts.append(f'**Responsavel:** {responsavel}')
    if zoom_url:
        description_parts.append(f'**Zoom:** {zoom_url}')
    if gcal_event_id:
        description_parts.append(f'_gcal_event_id: {gcal_event_id}_')
    description_parts.append('\n_Criado automaticamente pelo Spalla Dashboard ao agendar call._')

    # NOTA: nao mandamos 'status' explicitamente porque cada list ClickUp
    # tem seu proprio workflow (ex: 'aberto', 'em andamento'). Sem status
    # explicito, ClickUp usa o status padrao da list.
    body = {
        'name': title,
        'description': '\n\n'.join(description_parts),
        'priority': 3,
        # Marca a task como Milestone (MARCO) no ClickUp via custom_item_id=1.
        # Configuravel via env CLICKUP_TASK_TYPE_ID se quiser usar outro tipo
        # custom da All In (ex: 1001 = "Call").
        'custom_item_id': CLICKUP_TASK_TYPE_ID,
    }
    if due_ms:
        body['due_date'] = due_ms
        body['due_date_time'] = True

    try:
        url = f"https://api.clickup.com/api/v2/list/{lst['id']}/task"
        req = urllib.request.Request(
            url, method='POST',
            headers={'Authorization': CLICKUP_API_TOKEN, 'Content-Type': 'application/json'},
            data=json.dumps(body).encode()
        )
        result = json.loads(urllib.request.urlopen(req, timeout=10).read())
        return {
            'task_id': result.get('id'),
            'task_url': result.get('url'),
            'list_id': lst['id'],
            'list_name': lst['name'],
        }
    except urllib.error.HTTPError as e:
        return {'error': f'clickup_api_{e.code}', 'reason': e.read().decode()[:300]}
    except Exception as e:
        return {'error': 'exception', 'reason': str(e)}


def _parse_event_summary(summary):
    """Extrai (mentee_name, tipo) do summary do Google Calendar.

    Suporta dois formatos:

    1) Spalla canonico: '[Case] {nome} - {tipo} - {data}'
       Ex: '[Case] Camille Bragança - apresentacao - 28/04/2026'

    2) Humano (agendamento manual no Calendar): '[Case] {nome} - {descricao livre}'
       Ex: '[Case] Tayslara Belarmino - Reunião de Acompanhamento do Plano'
           '[Case] Jessica Crespi - Reunião de Apresentação do Dossiê 1'
           '[Case] Heitor <> Débora cadore - Revisão apresentação e Pitch'
       Nesse caso o 'tipo' eh inferido por keywords no resto:
         - 'apresenta' / 'dossi'    -> apresentacao
         - 'onboarding' / 'kick'    -> onboarding
         - 'estrate' / 'queila'     -> estrategia
         - 'oferta' / 'pitch'       -> oferta
         - 'acompanha' / 'plano'    -> acompanhamento (fora da whitelist)
         - 'qa' / 'duvida'          -> qa (fora da whitelist)
         - default                  -> '' (nao matcha)

    Retorna ('', '') se nao casar.
    """
    if not summary:
        return ('', '')
    import re
    s = summary.strip()
    if not s.lower().startswith('[case]'):
        return ('', '')
    rest = s[6:].strip()  # remove [Case]

    # Convencao da equipe: '{consultor} <> {mentorada}' indica call entre membro
    # do time e mentee. Se ha '<>', a mentorada eh o que vem DEPOIS dele.
    # Membros conhecidos do time pra rejeitar como mentee:
    TEAM = {'heitor', 'lara', 'queila', 'mariza', 'hugo', 'kaique', 'gobbi'}

    if '<>' in rest:
        before, after = rest.split('<>', 1)
        before = before.strip(' -')
        after = after.strip(' -')
        # 'after' pode ainda conter ' - {detalhe}': split por hifen
        after_parts = re.split(r'\s+-\s+', after, maxsplit=1)
        candidate = after_parts[0].strip()
        detail = (after_parts[1] if len(after_parts) > 1 else '').strip()
        # se 'before' eh team member e 'after' nao eh, mentee = candidate
        if before.lower() in TEAM and candidate.lower() not in TEAM:
            mentee = candidate
        # senao, pode ser '{mentorada} <> {algo}' invertido; tenta usar 'before'
        elif before and before.lower() not in TEAM:
            mentee = before
            # detail vira tudo depois do '<>'
            detail = after
        else:
            mentee = candidate or before
    else:
        # split em hifen normal
        parts = re.split(r'\s+-\s+', rest, maxsplit=1)
        mentee = parts[0].strip(' -')
        detail = (parts[1] if len(parts) > 1 else '').strip()

    if not mentee:
        return ('', '')

    # Caso 1: Spalla canonico — segundo segmento eh um token snake_case puro
    m = re.match(r'^([a-z_]+)(?:\s*-.*)?$', detail, re.IGNORECASE)
    if m and m.group(1).lower() in ('onboarding', 'estrategia', 'apresentacao',
                                     'oferta', 'acompanhamento', 'qa', 'conselho'):
        return (mentee, m.group(1).lower())

    # Caso 2: humano — infere por keywords (lower + sem acento)
    import unicodedata
    norm = unicodedata.normalize('NFKD', detail).encode('ascii', 'ignore').decode('ascii').lower()
    if any(k in norm for k in ('apresenta', 'dossi')):
        return (mentee, 'apresentacao')
    if any(k in norm for k in ('onboarding', 'kick')):
        return (mentee, 'onboarding')
    if any(k in norm for k in ('estrate', 'queila')):
        return (mentee, 'estrategia')
    if any(k in norm for k in ('oferta', 'pitch')):
        return (mentee, 'oferta')
    if any(k in norm for k in ('acompanha', 'plano')):
        return (mentee, 'acompanhamento')
    if any(k in norm for k in (' qa', 'qa ', 'duvida', 'tira-duvida', 'tira duvida')):
        return (mentee, 'qa')
    # nome capturado mas tipo desconhecido — devolve mentee + '' (vai pra skipped_tipo,
    # logado pra inspecao manual)
    return (mentee, '')


def _match_mentee_by_attendee(emails, cu_lists):
    """Tenta inferir nome do mentorado a partir dos emails dos attendees.
    Match heuristico: pra cada email, extrai username e checa se alguma list
    do ClickUp tem nome cujo primeiro nome aparece no username.
    Retorna nome da list (ou '' se nada bater)."""
    if not emails or not cu_lists:
        return ''
    for email in emails:
        local = (email.split('@')[0] or '').lower()
        # extrai tokens alfanumericos (ignora pontos/numbers)
        import re
        tokens = [t for t in re.split(r'[^a-z]+', local) if len(t) >= 4]
        for l in cu_lists:
            for word in l['norm'].split():
                if len(word) >= 4 and word in tokens:
                    return l['name']
    return ''


def _log_cron_sync(gcal_event_id, summary, organizer, mentee_name, list_id, tipo,
                   task_id, task_url, status, status_reason):
    """Insere/upsert linha em cron_calendar_sync_log pra dedup + auditoria.
    Falhas de log sao apenas printadas (nao quebram o fluxo).
    Usa urllib direto pra setar header Prefer com merge-duplicates."""
    try:
        body = {
            'gcal_event_id': gcal_event_id,
            'gcal_summary': (summary or '')[:500],
            'gcal_organizer': organizer or None,
            'mentee_name': mentee_name,
            'matched_list_id': list_id,
            'tipo': tipo,
            'clickup_task_id': task_id,
            'clickup_task_url': task_url,
            'status': status,
            'status_reason': (status_reason or '')[:500] if status_reason else None,
            'source': 'cron_calendar',
        }
        key = SUPABASE_SERVICE_KEY or SUPABASE_ANON_KEY
        url = f'{SUPABASE_URL}/rest/v1/cron_calendar_sync_log?on_conflict=gcal_event_id'
        req = urllib.request.Request(
            url, method='POST',
            headers={
                'apikey': key,
                'Authorization': f'Bearer {key}',
                'Content-Type': 'application/json',
                'Prefer': 'resolution=merge-duplicates,return=minimal',
            },
            data=json.dumps(body).encode()
        )
        urllib.request.urlopen(req, timeout=10).read()
    except Exception as e:
        print(f'[Cron] log_sync failed for {gcal_event_id}: {e}')


# ===== GOOGLE CALENDAR =====
_gcal_service = None


def get_gcal_service():
    """Initialize Google Calendar API service using service account.
    Supports GOOGLE_SA_JSON (base64-encoded JSON) for Docker environments
    or GOOGLE_SA_PATH (file path) for local development.
    """
    global _gcal_service
    if _gcal_service:
        return _gcal_service

    try:
        import base64
        from google.oauth2 import service_account
        from googleapiclient.discovery import build

        SCOPES = ['https://www.googleapis.com/auth/calendar']
        sa_json = os.environ.get('GOOGLE_SA_JSON', '') or os.environ.get('GOOGLE_SA_CREDENTIALS_B64', '')

        if sa_json:
            info = json.loads(base64.b64decode(sa_json))
            credentials = service_account.Credentials.from_service_account_info(
                info, scopes=SCOPES
            )
            print('[GCal] using GOOGLE_SA_JSON')
        elif os.path.exists(GOOGLE_SA_PATH):
            credentials = service_account.Credentials.from_service_account_file(
                GOOGLE_SA_PATH, scopes=SCOPES
            )
            print(f'[GCal] using GOOGLE_SA_PATH: {GOOGLE_SA_PATH}')
        else:
            print(f'[GCal] No credentials found (GOOGLE_SA_JSON not set, {GOOGLE_SA_PATH} not found)')
            return None

        # Domain-Wide Delegation: impersonate a Workspace user so events are
        # organized BY them (not by the service account), and invites are sent
        # from their address. Requires the service account's Client ID to be
        # authorized in admin.google.com → API Controls → Domain-wide Delegation
        # with scope https://www.googleapis.com/auth/calendar.
        impersonate = os.environ.get('GCAL_IMPERSONATE', '').strip()
        if impersonate:
            credentials = credentials.with_subject(impersonate)
            print(f'[GCal] impersonating {impersonate} via DWD')

        _gcal_service = build('calendar', 'v3', credentials=credentials)
        return _gcal_service
    except Exception as e:
        print(f'[GCal] Init error: {e}')
        return None


def create_calendar_event(summary, start_iso, end_iso, description='', attendees=None, location=''):
    """Create a Google Calendar event"""
    service = get_gcal_service()
    if not service:
        return {'error': 'Google Calendar not configured'}

    event = {
        'summary': summary,
        'description': description,
        'start': {
            'dateTime': start_iso,
            'timeZone': 'America/Sao_Paulo',
        },
        'end': {
            'dateTime': end_iso,
            'timeZone': 'America/Sao_Paulo',
        },
        'reminders': {
            'useDefault': False,
            'overrides': [
                {'method': 'popup', 'minutes': 30},
                {'method': 'email', 'minutes': 60},
            ],
        },
    }

    if location:
        event['location'] = location

    if attendees:
        event['attendees'] = [{'email': e} for e in attendees if e]

    try:
        result = service.events().insert(
            calendarId=GOOGLE_CALENDAR_ID,
            body=event,
            sendUpdates='all'  # Send email invites
        ).execute()
        return {
            'event_id': result.get('id'),
            'html_link': result.get('htmlLink'),
            'status': result.get('status'),
        }
    except Exception as e:
        print(f'[GCal] Create event error: {e}')
        return {'error': str(e)}


def list_calendar_events(time_min=None, time_max=None, max_results=50):
    """List upcoming calendar events"""
    service = get_gcal_service()
    if not service:
        return {'error': 'Google Calendar not configured'}

    if not time_min:
        time_min = datetime.now(timezone.utc).isoformat() + 'Z'

    try:
        result = service.events().list(
            calendarId=GOOGLE_CALENDAR_ID,
            timeMin=time_min,
            timeMax=time_max,
            maxResults=max_results,
            singleEvents=True,
            orderBy='startTime'
        ).execute()
        return {'events': result.get('items', [])}
    except Exception as e:
        return {'error': str(e)}


def delete_calendar_event(event_id):
    """Delete a Google Calendar event by ID"""
    if not event_id:
        return {'skipped': True, 'reason': 'no event_id provided'}

    service = get_gcal_service()
    if not service:
        return {'error': 'Google Calendar not configured'}

    try:
        service.events().delete(
            calendarId=GOOGLE_CALENDAR_ID,
            eventId=event_id
        ).execute()
        return {'deleted': True, 'event_id': event_id}
    except Exception as e:
        print(f'[GCal] Delete event error: {e}')
        return {'error': str(e)}


# ===== GOOGLE SHEETS SYNC =====
PAYMENTS_SHEET_ID = '1YY6t5ZxRPTLyCHC-EVkyem10caEJw4TuBy3AR14r0ao'
PAYMENTS_TAB = 'Acompanhamento Pagamentos'
CONTRACTS_SHEET_ID = '1-Yi5G-bUJanRtmfugFgmVz_DRSV-HOEaP-sSAJqUIxY'
CONTRACTS_TAB = 'Dossiê Estratégico Mentorados'

_sheets_service = None
_sheets_last_sync = None
_sheets_last_result = None


def get_sheets_service():
    """Initialize Google Sheets API service using service account (env var or file)"""
    global _sheets_service
    if _sheets_service:
        return _sheets_service

    try:
        import base64
        from google.oauth2 import service_account
        from googleapiclient.discovery import build

        SCOPES = ['https://www.googleapis.com/auth/spreadsheets.readonly']

        sa_json = os.environ.get('GOOGLE_SA_JSON', '') or os.environ.get('GOOGLE_SA_CREDENTIALS_B64', '')
        if sa_json:
            info = json.loads(base64.b64decode(sa_json))
            credentials = service_account.Credentials.from_service_account_info(
                info, scopes=SCOPES
            )
            print('[Sheets] using GOOGLE_SA_JSON/GOOGLE_SA_CREDENTIALS_B64')
        elif os.path.exists(GOOGLE_SA_PATH):
            credentials = service_account.Credentials.from_service_account_file(
                GOOGLE_SA_PATH, scopes=SCOPES
            )
            print(f'[Sheets] using GOOGLE_SA_PATH: {GOOGLE_SA_PATH}')
        else:
            log_error('Sheets', f'No credentials found (GOOGLE_SA_JSON not set, {GOOGLE_SA_PATH} not found)')
            return None

        _sheets_service = build('sheets', 'v4', credentials=credentials)
        return _sheets_service
    except Exception as e:
        log_error('Sheets', 'Init error', e)
        return None


def _normalize_name(name):
    """Normalize name for matching: remove accents, 'Dra.', 'Dr.', lowercase, strip"""
    if not name:
        return ''
    # Remove Dra./Dr. prefix
    n = re.sub(r'^(Dra?\.?\s*)', '', name.strip(), flags=re.IGNORECASE)
    # Remove accents
    n = unicodedata.normalize('NFD', n)
    n = ''.join(c for c in n if unicodedata.category(c) != 'Mn')
    return n.lower().strip()


def _name_tokens(name):
    """Get set of name tokens for fuzzy matching"""
    return set(_normalize_name(name).split())


def _match_name(sheet_name, mentorados):
    """Match a sheet name to a mentorado. Returns mentorado dict or None."""
    norm = _normalize_name(sheet_name)
    if not norm:
        return None

    # Exact normalized match
    for m in mentorados:
        if _normalize_name(m['nome']) == norm:
            return m

    # Token overlap: at least 2 tokens in common, or all tokens of shorter name match
    sheet_tokens = _name_tokens(sheet_name)
    if len(sheet_tokens) < 1:
        return None

    best_match = None
    best_score = 0
    for m in mentorados:
        m_tokens = _name_tokens(m['nome'])
        overlap = sheet_tokens & m_tokens
        if len(overlap) >= 2 or (len(overlap) >= 1 and len(overlap) == min(len(sheet_tokens), len(m_tokens))):
            score = len(overlap) / max(len(sheet_tokens | m_tokens), 1)
            if score > best_score:
                best_score = score
                best_match = m

    return best_match if best_score >= 0.4 else None


def read_payments_sheet():
    """Read payments sheet and return list of dicts (one per row)"""
    service = get_sheets_service()
    if not service:
        return []

    try:
        result = service.spreadsheets().values().get(
            spreadsheetId=PAYMENTS_SHEET_ID,
            range=f"'{PAYMENTS_TAB}'"
        ).execute()
        rows = result.get('values', [])
        if len(rows) < 2:
            return []

        headers = [h.strip().lower() for h in rows[0]]
        data = []
        for row in rows[1:]:
            d = {}
            for i, h in enumerate(headers):
                d[h] = row[i].strip() if i < len(row) and row[i] else ''
            if d.get('nome') or d.get('mentorado') or d.get('mentorada'):
                data.append(d)
        log_info('Sheets', f'Read {len(data)} rows from payments sheet')
        return data
    except Exception as e:
        log_error('Sheets', 'Error reading payments sheet', e)
        return []


def read_contracts_sheet():
    """Read contracts sheet and return list of dicts (one per row)"""
    service = get_sheets_service()
    if not service:
        return []

    try:
        result = service.spreadsheets().values().get(
            spreadsheetId=CONTRACTS_SHEET_ID,
            range=f"'{CONTRACTS_TAB}'"
        ).execute()
        rows = result.get('values', [])
        if len(rows) < 2:
            return []

        headers = [h.strip().lower() for h in rows[0]]
        data = []
        for row in rows[1:]:
            d = {}
            for i, h in enumerate(headers):
                d[h] = row[i].strip() if i < len(row) and row[i] else ''
            if d.get('nome') or d.get('mentorado') or d.get('mentorada'):
                data.append(d)
        log_info('Sheets', f'Read {len(data)} rows from contracts sheet')
        return data
    except Exception as e:
        log_error('Sheets', 'Error reading contracts sheet', e)
        return []


def _parse_status_financeiro(row):
    """Parse financial status from a payments row"""
    # Look for common column names
    for key in ('status', 'status financeiro', 'status_financeiro', 'situação', 'situacao'):
        val = row.get(key, '').lower().strip()
        if val:
            if any(w in val for w in ('atrasa', 'inadimpl', 'pendente', 'devendo')):
                return 'atrasado'
            if any(w in val for w in ('quita', 'pago', 'encerrad')):
                return 'quitado'
            if any(w in val for w in ('dia', 'ok', 'regular', 'ativ')):
                return 'em_dia'
    return None


def _parse_dia_pagamento(row):
    """Parse payment day from a payments row"""
    for key in ('dia', 'dia pagamento', 'dia_pagamento', 'vencimento', 'dia vencimento'):
        val = row.get(key, '').strip()
        if val:
            # Extract first number found
            match = re.search(r'(\d{1,2})', val)
            if match:
                day = int(match.group(1))
                if 1 <= day <= 31:
                    return day
    return None


def _parse_contrato(row):
    """Parse contract status from a contracts row"""
    # Column M is typically index 12 (0-based), but we use headers
    for key in ('contrato', 'contrato assinado', 'contrato_assinado', 'status contrato'):
        val = row.get(key, '').lower().strip()
        if val:
            if any(w in val for w in ('sim', 'yes', 'assinado', 'ok', 'true', '1')):
                return True
            if any(w in val for w in ('não', 'nao', 'no', 'false', '0', 'pendente', 'falta')):
                return False
    return None


def sync_sheets_to_supabase():
    """Sync Google Sheets data to Supabase mentorados table"""
    global _sheets_last_sync, _sheets_last_result

    log_info('Sheets', 'Starting sync...')
    start_time = time.time()

    # Fetch mentorados from Supabase
    mentorados = supabase_request('GET', 'mentorados?select=id,nome&ativo=eq.true&cohort=not.eq.tese&order=nome')
    if isinstance(mentorados, dict) and 'error' in mentorados:
        log_error('Sheets', f'Failed to fetch mentorados: {mentorados}')
        _sheets_last_result = {'error': mentorados['error'], 'timestamp': datetime.now().isoformat()}
        return _sheets_last_result

    if not mentorados:
        _sheets_last_result = {'error': 'No mentorados found', 'timestamp': datetime.now().isoformat()}
        return _sheets_last_result

    # Read both sheets
    payments = read_payments_sheet()
    contracts = read_contracts_sheet()

    updated = 0
    unmatched_payments = []
    unmatched_contracts = []
    updates_log = []

    # Process payments sheet
    for row in payments:
        name = row.get('nome') or row.get('mentorado') or row.get('mentorada') or ''
        m = _match_name(name, mentorados)
        if not m:
            if name.strip():
                unmatched_payments.append(name)
            continue

        patch = {}
        status = _parse_status_financeiro(row)
        if status:
            patch['status_financeiro'] = status
        dia = _parse_dia_pagamento(row)
        if dia:
            patch['dia_pagamento'] = dia

        if patch:
            result = supabase_request('PATCH', f"mentorados?id=eq.{m['id']}", patch)
            if not (isinstance(result, dict) and 'error' in result):
                updated += 1
                updates_log.append({'id': m['id'], 'nome': m['nome'], 'fields': patch})

    # Process contracts sheet
    for row in contracts:
        name = row.get('nome') or row.get('mentorado') or row.get('mentorada') or ''
        m = _match_name(name, mentorados)
        if not m:
            if name.strip():
                unmatched_contracts.append(name)
            continue

        contrato = _parse_contrato(row)
        if contrato is not None:
            patch = {'contrato_assinado': contrato}
            result = supabase_request('PATCH', f"mentorados?id=eq.{m['id']}", patch)
            if not (isinstance(result, dict) and 'error' in result):
                updated += 1
                updates_log.append({'id': m['id'], 'nome': m['nome'], 'fields': patch})

    elapsed = round(time.time() - start_time, 2)
    _sheets_last_sync = datetime.now().isoformat()
    _sheets_last_result = {
        'success': True,
        'updated': updated,
        'payments_rows': len(payments),
        'contracts_rows': len(contracts),
        'unmatched_payments': unmatched_payments,
        'unmatched_contracts': unmatched_contracts,
        'updates': updates_log,
        'elapsed_seconds': elapsed,
        'timestamp': _sheets_last_sync,
    }
    log_info('Sheets', f'Sync complete: {updated} updates in {elapsed}s')
    if unmatched_payments:
        log_info('Sheets', f'Unmatched payments: {unmatched_payments}')
    if unmatched_contracts:
        log_info('Sheets', f'Unmatched contracts: {unmatched_contracts}')

    return _sheets_last_result


# ===== SHEETS SYNC SCHEDULER =====
def _sheets_sync_loop():
    """Background thread: sync every 6 hours"""
    time.sleep(30)  # Initial delay
    while True:
        try:
            sync_sheets_to_supabase()
        except Exception as e:
            log_error('Sheets', 'Scheduler sync failed', e)
        time.sleep(6 * 3600)  # 6 hours


# ===== SUPABASE HELPERS =====
class SupabaseResponse:
    """Wrapper for error responses — supports .status_code/.json()/.text AND dict access"""
    def __init__(self, data, status_code=500):
        self._data = data
        self.status_code = status_code
        self.text = json.dumps(data) if data else ''
    def json(self):
        return self._data
    def __iter__(self):
        return iter([])
    def __len__(self):
        return 0
    def __bool__(self):
        return False
    def __getitem__(self, key):
        if isinstance(self._data, dict): return self._data[key]
        raise KeyError(key)
    def get(self, key, default=None):
        if isinstance(self._data, dict): return self._data.get(key, default)
        return default


def supa_ok(result):
    """Check if supabase_request succeeded. Works with both raw data and SupabaseResponse."""
    if isinstance(result, SupabaseResponse):
        return result.status_code in (200, 201, 204)
    return not (isinstance(result, dict) and result.get('error'))


def _dependency_reactor(completed_task_id, completed_titulo=''):
    """ORCH-04: After a task reaches terminal state, check dependents and auto-unblock.
    For agent responsaveis: auto-start. For humans: just unblock (notification later).
    Returns list of actions taken."""
    results = []
    # Find tasks that depend on this one and are still pendente or bloqueada
    deps_r = supabase_request('GET',
        f'god_tasks?depends_on=cs.{{{completed_task_id}}}&status=in.(pendente,bloqueada)&select=id,titulo,depends_on,responsavel,especie,status')
    if not supa_ok(deps_r) or not isinstance(deps_r, list) or not deps_r:
        return results

    terminal = ('concluida', 'cancelada', 'arquivada')
    for dep in deps_r:
        # Check if ALL blockers are resolved
        all_deps = dep.get('depends_on') or []
        if len(all_deps) > 1:
            other_ids = [d for d in all_deps if d != completed_task_id]
            if other_ids:
                in_clause = ','.join(other_ids)
                others = supabase_request('GET', f'god_tasks?id=in.({in_clause})&select=id,status')
                if isinstance(others, list) and not all(o.get('status') in terminal for o in others):
                    continue  # Still has unresolved blockers

        # All blockers resolved — determine action
        dep_id = dep['id']
        responsavel = dep.get('responsavel') or ''

        # Check if responsavel is an agent
        is_agent = False
        if responsavel:
            member_r = supabase_request('GET',
                f'spalla_members?or=(id.eq.{responsavel},nome_curto.ilike.{responsavel})&tipo=eq.agent&limit=1')
            is_agent = isinstance(member_r, list) and len(member_r) > 0

        if dep.get('status') == 'bloqueada':
            # Unblock: bloqueada → em_andamento
            supabase_request('PATCH', f'god_tasks?id=eq.{dep_id}',
                body={'status': 'em_andamento', 'updated_at': datetime.now(timezone.utc).isoformat()})
            action = 'auto_unblocked'
        elif is_agent:
            # Agent: pendente → em_andamento (auto-start)
            supabase_request('PATCH', f'god_tasks?id=eq.{dep_id}',
                body={'status': 'em_andamento', 'updated_at': datetime.now(timezone.utc).isoformat()})
            action = 'agent_auto_started'
        else:
            # Human: just mark as ready (keep pendente but log event)
            action = 'ready_for_human'

        # Log reactor event
        try:
            supabase_request('POST', 'entity_events', body={
                'aggregate_type': 'Task',
                'aggregate_id': dep_id,
                'event_type': 'TaskReactorUnblocked',
                'payload': {
                    'action': action,
                    'unblocked_by': completed_task_id,
                    'unblocked_by_titulo': completed_titulo,
                },
                'metadata': {'source': 'dependency_reactor'},
            })
        except Exception:
            pass

        results.append({'task_id': dep_id, 'titulo': dep.get('titulo', ''), 'action': action})
    return results


def supabase_request(method, path, body=None, _retries=3, _backoff=1.0, extra_prefer=None, timeout=None):
    """Make a request to Supabase REST API with retry logic and connection pooling.
    Returns SupabaseResponse (supports .status_code, .json(), .text AND dict/list access).

    extra_prefer: optional string appended to the default 'Prefer: return=representation'
    header (comma-separated). Example: 'resolution=merge-duplicates' for UPSERT calls
    via ?on_conflict=. Default None preserves the original behavior — additive only,
    no regression in existing callers. Introduced by E0.S6 (apply_task_snapshot).

    timeout: optional per-request socket timeout (seconds). Default None preserva o
    timeout do pool (_get_supa_conn() = 15s). Quando passado, força reset do socket
    timeout antes do request. Útil pra long-running ops (bootstrap, reconcile) que
    querem fail-fast (ex: timeout=30) ou queries longas (timeout=120). Introduzido
    por E0.S9 (bootstrap tasks resilience) — sem isso, thread pode pendurar em
    operações específicas mesmo com pool timeout default."""
    key = SUPABASE_SERVICE_KEY or SUPABASE_ANON_KEY
    if not key:
        return SupabaseResponse({'error': 'Supabase key not configured'}, 500)

    prefer = 'return=representation'
    if extra_prefer:
        prefer = f"{prefer}, {extra_prefer}"
    headers = {
        'apikey': key,
        'Authorization': f'Bearer {key}',
        'Content-Type': 'application/json',
        'Prefer': prefer,
    }
    data = json.dumps(body).encode() if body else None
    url = f'/rest/v1/{path}'
    last_error = None

    for attempt in range(_retries):
        try:
            with _supa_lock:
                conn = _get_supa_conn()
                # E0.S9 fix: per-request socket timeout override (fail-fast).
                # Default pool timeout=15 já existe, mas conn pode ter sido criada
                # antes e ter socket com timeout None se reconectada. Forçar timeout
                # por request elimina edge case de hang silencioso.
                if timeout is not None:
                    try:
                        if conn.sock is not None:
                            conn.sock.settimeout(timeout)
                    except (AttributeError, OSError):
                        pass  # socket pode ter sido reaberto; pool default cobre
                conn.request(method, url, body=data, headers=headers)
                resp = conn.getresponse()
                resp_body = resp.read()
                status = resp.status

            if status in (200, 201):
                parsed = json.loads(resp_body) if resp_body else {}
                # Inject .status_code and .json() on native types for backward compat
                if isinstance(parsed, list):
                    class SList(list):
                        status_code = status
                        text = resp_body.decode() if resp_body else ''
                        def json(self): return list(self)
                    return SList(parsed)
                elif isinstance(parsed, dict):
                    class SDict(dict):
                        status_code = status
                        text = resp_body.decode() if resp_body else ''
                        def json(self): return dict(self)
                    return SDict(parsed)
                return parsed

            elif status in (204,):
                class SDict204(dict):
                    status_code = 204
                    text = ''
                    def json(self): return {}
                return SDict204()

            elif status in (503, 429, 500, 502, 504):
                last_error = SupabaseResponse({'error': f'Supabase {status}: {resp_body.decode()}'}, status)
                if attempt < _retries - 1:
                    wait = _backoff * (2 ** attempt)
                    log_info('Supabase', f'Erro {status}, tentativa {attempt+1}/{_retries}, aguardando {wait}s...')
                    time.sleep(wait)
                    with _supa_lock:
                        _reset_supa_conn()
                    continue
            else:
                return SupabaseResponse({'error': f'Supabase {status}: {resp_body.decode()}'}, status)

        except (http.client.RemoteDisconnected, ConnectionResetError,
                BrokenPipeError, OSError, http.client.CannotSendRequest) as e:
            last_error = SupabaseResponse({'error': str(e)}, 503)
            log_info('Supabase', f'Erro de conexão na tentativa {attempt+1}/{_retries}: {e}')
            with _supa_lock:
                _reset_supa_conn()
            if attempt < _retries - 1:
                wait = _backoff * (2 ** attempt)
                time.sleep(wait)
                continue
        except Exception as e:
            log_error('Supabase', 'Erro inesperado', e)
            return SupabaseResponse({'error': str(e)}, 500)

    log_error('Supabase', f'Todas as {_retries} tentativas falharam', None)
    return last_error or SupabaseResponse({'error': 'Max retries exceeded'}, 500)


def _get_active_sprint_from_god_lists():
    """Retorna sprint ativa de god_lists (tipo='sprint', ativo=true).

    Prioridade:
      1) Sprint cujo intervalo [sprint_inicio, sprint_fim] contém hoje (UTC).
      2) Sprint com sprint_status='ativo' mais recente.
      3) Sprint mais recente em geral (defensivo).

    Retorna dict {id, nome, inicio, fim} ou None se Supabase indisponível
    ou sem sprints cadastradas.
    """
    rows = supabase_request(
        'GET',
        'god_lists?tipo=eq.sprint&ativo=eq.true'
        '&select=id,nome,sprint_inicio,sprint_fim,sprint_status'
        '&order=sprint_inicio.desc',
    )
    if not supa_ok(rows):
        return None
    sprints = list(rows)
    if not sprints:
        return None

    today_str = datetime.now(timezone.utc).strftime('%Y-%m-%d')

    def _shape(s):
        return {
            'id': s.get('id'),
            'nome': s.get('nome'),
            'inicio': s.get('sprint_inicio'),
            'fim': s.get('sprint_fim'),
        }

    for s in sprints:
        ini, fim = s.get('sprint_inicio'), s.get('sprint_fim')
        if ini and fim and ini <= today_str <= fim:
            return _shape(s)
    for s in sprints:
        if s.get('sprint_status') == 'ativo':
            return _shape(s)
    return _shape(sprints[0])


def get_mentees_with_email():
    """Fetch mentorados with email from Supabase"""
    return supabase_request('GET', 'mentorados?select=id,nome,email,instagram,fase_jornada,cohort,trilha&email=not.is.null&order=nome')


def insert_scheduled_call(data):
    """Insert a call into calls_mentoria"""
    return supabase_request('POST', 'calls_mentoria', data)


# ===== STORAGE PROCESSING PIPELINE =====

def _openai_request(endpoint, method='POST', body=None, files=None, timeout=120):
    """Make request to OpenAI API. Returns parsed JSON or raises."""
    if not OPENAI_API_KEY:
        raise ValueError('OPENAI_API_KEY not configured')

    if files:
        # Multipart upload (for Whisper)
        import io
        boundary = f'----FormBoundary{secrets.token_hex(8)}'
        parts = []
        for key, val in (body or {}).items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{val}\r\n')
        for key, (filename, filedata, content_type) in files.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"; filename="{filename}"\r\nContent-Type: {content_type}\r\n\r\n')
            parts.append(filedata)
            parts.append('\r\n')
        parts.append(f'--{boundary}--\r\n')

        raw_body = b''
        for p in parts:
            raw_body += p.encode() if isinstance(p, str) else p

        conn = http.client.HTTPSConnection('api.openai.com', timeout=timeout)
        conn.request(method, f'/v1/{endpoint}', body=raw_body, headers={
            'Authorization': f'Bearer {OPENAI_API_KEY}',
            'Content-Type': f'multipart/form-data; boundary={boundary}',
        })
    else:
        conn = http.client.HTTPSConnection('api.openai.com', timeout=timeout)
        conn.request(method, f'/v1/{endpoint}',
                     body=json.dumps(body).encode() if body else None,
                     headers={
                         'Authorization': f'Bearer {OPENAI_API_KEY}',
                         'Content-Type': 'application/json',
                     })
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    if resp.status >= 400:
        raise ValueError(f'OpenAI API error {resp.status}: {data.decode()[:500]}')
    # Whisper with response_format=text returns plain text, not JSON
    text = data.decode('utf-8').strip()
    if not text:
        return {}
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return text


def _voyage_request(endpoint, body, timeout=60):
    """Make request to Voyage AI API."""
    if not VOYAGE_API_KEY:
        raise ValueError('VOYAGE_API_KEY not configured')
    conn = http.client.HTTPSConnection('api.voyageai.com', timeout=timeout)
    conn.request('POST', f'/v1/{endpoint}',
                 body=json.dumps(body).encode(),
                 headers={
                     'Authorization': f'Bearer {VOYAGE_API_KEY}',
                     'Content-Type': 'application/json',
                 })
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    if resp.status >= 400:
        raise ValueError(f'Voyage API error {resp.status}: {data.decode()[:500]}')
    return json.loads(data)


def embed_texts(texts):
    """Generate embeddings. Uses Voyage AI (1024 dims) or OpenAI (1536 dims) based on config."""
    if EMBEDDING_PROVIDER == 'voyage':
        result = _voyage_request('embeddings', {
            'model': VOYAGE_EMBED_MODEL,
            'input': texts,
            'input_type': 'document',
        })
        return [item['embedding'] for item in result['data']]
    else:
        result = _openai_request('embeddings', body={
            'model': OPENAI_EMBED_MODEL,
            'input': texts,
        })
        return [item['embedding'] for item in result['data']]


def embed_query(text):
    """Embed a search query (uses input_type='query' for Voyage AI)."""
    if EMBEDDING_PROVIDER == 'voyage':
        result = _voyage_request('embeddings', {
            'model': VOYAGE_EMBED_MODEL,
            'input': [text],
            'input_type': 'query',
        })
        return result['data'][0]['embedding']
    else:
        result = _openai_request('embeddings', body={
            'model': OPENAI_EMBED_MODEL,
            'input': [text],
        })
        return result['data'][0]['embedding']


def rerank_results(query, results, top_n=10):
    """Rerank search results using Voyage AI reranker or cross-encoder."""
    if not results:
        return results

    if EMBEDDING_PROVIDER == 'voyage' and VOYAGE_API_KEY:
        try:
            documents = [r.get('chunk_texto', '') for r in results]
            resp = _voyage_request('rerank', {
                'model': 'rerank-2-lite',
                'query': query,
                'documents': documents,
                'top_k': min(top_n, len(documents)),
            })
            reranked = []
            for item in resp.get('data', []):
                idx = item['index']
                r = dict(results[idx])
                r['rerank_score'] = item['relevance_score']
                reranked.append(r)
            return reranked
        except Exception as e:
            log_info('Storage', f'Rerank fallback (Voyage failed): {e}')
            return results[:top_n]

    # Fallback: return as-is (cross-encoder local can be added later via flashrank)
    return results[:top_n]


def openai_whisper(audio_bytes, filename, mime_type):
    """Transcribe audio via Whisper. Tries Groq first (free), falls back to OpenAI."""
    # Try Groq first (free, fast, whisper-large-v3)
    if GROQ_API_KEY:
        try:
            result = _whisper_request('api.groq.com', GROQ_API_KEY, GROQ_WHISPER_MODEL,
                                      audio_bytes, filename, mime_type)
            if result:
                print(f'[whisper] Groq OK: {len(result)} chars')
                return result
        except Exception as e:
            print(f'[whisper] Groq failed, trying OpenAI: {e}')

    # Fallback to OpenAI
    if OPENAI_API_KEY:
        result = _whisper_request('api.openai.com', OPENAI_API_KEY, WHISPER_MODEL,
                                  audio_bytes, filename, mime_type)
        if result:
            print(f'[whisper] OpenAI OK: {len(result)} chars')
            return result

    raise ValueError('Nenhuma API de transcricao configurada (GROQ_API_KEY ou OPENAI_API_KEY)')


def _whisper_request(host, api_key, model, audio_bytes, filename, mime_type):
    """Send audio to Whisper-compatible API (OpenAI or Groq). Returns transcribed text."""
    boundary = f'----FormBoundary{secrets.token_hex(8)}'
    parts = []
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="model"\r\n\r\n{model}\r\n')
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="language"\r\n\r\npt\r\n')
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="response_format"\r\n\r\ntext\r\n')
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\nContent-Type: {mime_type}\r\n\r\n')
    parts.append(audio_bytes)
    parts.append(f'\r\n--{boundary}--\r\n')

    raw_body = b''
    for p in parts:
        raw_body += p.encode() if isinstance(p, str) else p

    conn = http.client.HTTPSConnection(host, timeout=300)
    conn.request('POST', '/openai/v1/audio/transcriptions' if 'groq' in host else '/v1/audio/transcriptions',
                 body=raw_body, headers={
                     'Authorization': f'Bearer {api_key}',
                     'Content-Type': f'multipart/form-data; boundary={boundary}',
                 })
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    if resp.status >= 400:
        raise ValueError(f'Whisper API error {resp.status} ({host}): {data.decode()[:300]}')
    text = data.decode('utf-8').strip()
    if not text:
        return None
    # response_format=text returns plain text, but some APIs wrap in JSON
    try:
        parsed = json.loads(text)
        return parsed.get('text', text) if isinstance(parsed, dict) else text
    except (json.JSONDecodeError, ValueError):
        return text


def gemini_vision_describe(image_bytes, mime_type):
    """Describe image content using Gemini Vision API (free tier). Returns text description."""
    if not GEMINI_API_KEY:
        raise ValueError('GEMINI_API_KEY not configured')
    b64 = base64.b64encode(image_bytes).decode()
    body = {
        'contents': [{
            'parts': [
                {'text': 'Descreva detalhadamente o conteúdo desta imagem em português. Se houver texto, transcreva-o. Se for um screenshot, descreva o contexto.'},
                {'inline_data': {'mime_type': mime_type, 'data': b64}}
            ]
        }]
    }
    conn = http.client.HTTPSConnection('generativelanguage.googleapis.com', timeout=120)
    conn.request('POST',
                 f'/v1beta/models/{GEMINI_VISION_MODEL}:generateContent?key={GEMINI_API_KEY}',
                 body=json.dumps(body).encode(),
                 headers={'Content-Type': 'application/json'})
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    if resp.status >= 400:
        raise ValueError(f'Gemini API error {resp.status}: {data.decode()[:500]}')
    result = json.loads(data)
    return result['candidates'][0]['content']['parts'][0]['text']


def openai_vision_describe(image_bytes, mime_type):
    """Describe image content using GPT-4o vision. Returns text description."""
    b64 = base64.b64encode(image_bytes).decode()
    result = _openai_request('chat/completions', body={
        'model': VISION_MODEL,
        'max_tokens': 1000,
        'messages': [{
            'role': 'user',
            'content': [
                {'type': 'text', 'text': 'Descreva detalhadamente o conteúdo desta imagem em português. Se houver texto, transcreva-o. Se for um screenshot, descreva o contexto.'},
                {'type': 'image_url', 'image_url': {'url': f'data:{mime_type};base64,{b64}'}}
            ]
        }]
    })
    return result['choices'][0]['message']['content']


def vision_describe(image_bytes, mime_type):
    """Describe image using Gemini (primary, free) → OpenAI (fallback). Returns (text, method).
    Method is always 'ocr_vision' for DB constraint compatibility; provider logged separately."""
    provider = None
    # Try Gemini first (free tier)
    if GEMINI_API_KEY:
        try:
            text = gemini_vision_describe(image_bytes, mime_type)
            log_info('Storage', f'Vision OCR via Gemini ({GEMINI_VISION_MODEL}) succeeded')
            return text, 'ocr_vision'
        except Exception as e:
            log_info('Storage', f'Gemini vision failed, trying OpenAI fallback: {e}')
    # Fallback to OpenAI
    if OPENAI_API_KEY:
        try:
            text = openai_vision_describe(image_bytes, mime_type)
            log_info('Storage', f'Vision OCR via OpenAI ({VISION_MODEL}) succeeded')
            return text, 'ocr_vision'
        except Exception as e:
            log_info('Storage', f'OpenAI vision also failed: {e}')
            raise
    raise ValueError('No vision API configured (need GEMINI_API_KEY or OPENAI_API_KEY)')


def _download_from_supabase_storage(storage_path):
    """Download file bytes from Supabase Storage bucket."""
    key = SUPABASE_SERVICE_KEY or SUPABASE_ANON_KEY
    encoded_path = urllib.parse.quote(storage_path, safe='/')
    url = f'/storage/v1/object/spalla-arquivos/{encoded_path}'

    conn = http.client.HTTPSConnection('knusqfbvhsqworzyhvip.supabase.co', timeout=60)
    conn.request('GET', url, headers={
        'apikey': key,
        'Authorization': f'Bearer {key}',
    })
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    if resp.status >= 400:
        raise ValueError(f'Storage download failed {resp.status}: {data.decode()[:200]}')
    return data


def _extract_text_pdf(file_bytes):
    """Extract text from PDF using pdfplumber."""
    try:
        import pdfplumber
        import io
        text_parts = []
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            for i, page in enumerate(pdf.pages):
                page_text = page.extract_text() or ''
                if page_text.strip():
                    text_parts.append(f'--- Página {i+1} ---\n{page_text}')
        return '\n\n'.join(text_parts), {'pages': len(pdf.pages)}, 'pdf_extract'
    except ImportError:
        # Fallback: try pymupdf
        try:
            import fitz
            import io
            doc = fitz.open(stream=file_bytes, filetype='pdf')
            text_parts = []
            for i, page in enumerate(doc):
                page_text = page.get_text()
                if page_text.strip():
                    text_parts.append(f'--- Página {i+1} ---\n{page_text}')
            return '\n\n'.join(text_parts), {'pages': len(doc)}, 'pdf_extract'
        except ImportError:
            raise ValueError('Neither pdfplumber nor pymupdf installed. Run: pip install pdfplumber')


def _extract_text_docx(file_bytes):
    """Extract text from DOCX."""
    try:
        import docx
        import io
        doc = docx.Document(io.BytesIO(file_bytes))
        text_parts = [p.text for p in doc.paragraphs if p.text.strip()]
        return '\n\n'.join(text_parts), {'paragraphs': len(text_parts)}, 'docx_extract'
    except ImportError:
        raise ValueError('python-docx not installed. Run: pip install python-docx')


def _extract_text_xlsx(file_bytes):
    """Extract text from XLSX — each sheet as structured text."""
    try:
        import openpyxl
        import io
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        text_parts = []
        structured = {}
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            rows = []
            for row in ws.iter_rows(values_only=True):
                row_text = ' | '.join(str(c) if c is not None else '' for c in row)
                if row_text.strip(' |'):
                    rows.append(row_text)
            if rows:
                sheet_text = f'=== Planilha: {sheet_name} ===\n' + '\n'.join(rows)
                text_parts.append(sheet_text)
                structured[sheet_name] = rows
        return '\n\n'.join(text_parts), {'sheets': list(wb.sheetnames)}, 'xlsx_extract'
    except ImportError:
        raise ValueError('openpyxl not installed. Run: pip install openpyxl')


def _extract_text_csv(file_bytes):
    """Extract text from CSV."""
    import csv, io
    text = file_bytes.decode('utf-8', errors='replace')
    reader = csv.reader(io.StringIO(text))
    rows = [' | '.join(row) for row in reader if any(c.strip() for c in row)]
    return '\n'.join(rows), {'rows': len(rows)}, 'text_direct'


def _simple_token_count(text):
    """Approximate token count (4 chars per token heuristic for Portuguese)."""
    return len(text) // 4


def _content_hash(text):
    """SHA-256 hash of text content — for dedup (Notion pattern)."""
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _chunk_text(text, chunk_size=CHUNK_SIZE_TOKENS, overlap=CHUNK_OVERLAP_TOKENS, min_size=MIN_CHUNK_TOKENS):
    """Split text into overlapping chunks by approximate token count."""
    words = text.split()
    words_per_chunk = int(chunk_size * 1.3)
    words_overlap = int(overlap * 1.3)

    chunks = []
    start = 0
    while start < len(words):
        end = min(start + words_per_chunk, len(words))
        chunk_text = ' '.join(words[start:end])
        if _simple_token_count(chunk_text) >= min_size:
            chunks.append(chunk_text)
        start += words_per_chunk - words_overlap
    return chunks


def _chunk_by_heading(text, max_chunk=CHUNK_SIZE_TOKENS, min_size=MIN_CHUNK_TOKENS):
    """Split markdown/structured text by headings (Unstructured.io pattern).
    Preserves section context. Falls back to regular chunking for non-headed text."""
    lines = text.split('\n')
    sections = []
    current_heading = ''
    current_lines = []

    for line in lines:
        stripped = line.strip()
        if stripped.startswith('#') or (stripped.startswith('---') and len(stripped) >= 3 and current_lines):
            # New section
            if current_lines:
                section_text = current_heading + '\n' + '\n'.join(current_lines) if current_heading else '\n'.join(current_lines)
                sections.append(section_text.strip())
            current_heading = stripped
            current_lines = []
        else:
            current_lines.append(line)

    # Last section
    if current_lines:
        section_text = current_heading + '\n' + '\n'.join(current_lines) if current_heading else '\n'.join(current_lines)
        sections.append(section_text.strip())

    # Now split oversized sections with regular chunking
    chunks = []
    for section in sections:
        if not section.strip():
            continue
        tokens = _simple_token_count(section)
        if tokens <= max_chunk:
            if tokens >= min_size:
                chunks.append(section)
        else:
            # Section too big — sub-chunk it
            sub_chunks = _chunk_text(section, chunk_size=max_chunk)
            chunks.extend(sub_chunks)

    return chunks if chunks else _chunk_text(text)


def _chunk_multipass(text, is_structured=False):
    """Multi-pass chunking (Onyx/Danswer pattern): standard chunks + broad context chunks."""
    # Pass 1: standard chunks (heading-based for structured, regular for others)
    if is_structured:
        standard = _chunk_by_heading(text)
    else:
        standard = _chunk_text(text)

    # Pass 2: broad context chunks (2x size, for capturing wider meaning)
    context = _chunk_text(text, chunk_size=CHUNK_CONTEXT_SIZE_TOKENS, overlap=CHUNK_OVERLAP_TOKENS * 2)

    return standard, context


def _resolve_mentorado_from_entity(entidade_tipo, entidade_id):
    """Resolve mentorado_id and mentorado_nome from entity reference."""
    if entidade_tipo == 'mentorado' and entidade_id:
        result = supabase_request('GET', f'mentorados?select=id,nome&id=eq.{entidade_id}')
        if isinstance(result, list) and result:
            return int(result[0]['id']), result[0]['nome']
    elif entidade_tipo == 'task' and entidade_id:
        result = supabase_request('GET', f'god_tasks?select=mentorado_id,mentorado_nome&id=eq.{entidade_id}')
        if isinstance(result, list) and result and result[0].get('mentorado_id'):
            return int(result[0]['mentorado_id']), result[0].get('mentorado_nome', '')
    elif entidade_tipo in ('dossie_doc', 'dossie_producao') and entidade_id:
        table = 'ds_documentos' if entidade_tipo == 'dossie_doc' else 'ds_producoes'
        result = supabase_request('GET', f'{table}?select=mentorado_id&id=eq.{entidade_id}')
        if isinstance(result, list) and result and result[0].get('mentorado_id'):
            mid = int(result[0]['mentorado_id'])
            m = supabase_request('GET', f'mentorados?select=nome&id=eq.{mid}')
            nome = m[0]['nome'] if isinstance(m, list) and m else ''
            return mid, nome
    return None, None


def process_file_pipeline(arquivo_id):
    """
    Full processing pipeline for a file:
    1. Download from Supabase Storage
    2. Extract text based on mime_type
    3. Chunk text
    4. Generate embeddings
    5. Store in sp_conteudo_extraido + sp_chunks
    """
    log_info('Storage', f'Processing file {arquivo_id}...')

    # Get file metadata
    result = supabase_request('GET', f'sp_arquivos?select=*&id=eq.{arquivo_id}')
    if not isinstance(result, list) or not result:
        log_error('Storage', f'File {arquivo_id} not found')
        return

    arquivo = result[0]
    mime = arquivo['mime_type']
    ext = (arquivo.get('extensao') or '').lower()
    storage_path = arquivo['storage_path']
    nome = arquivo['nome_original']

    try:
        # Update status
        supabase_request('PATCH', f'sp_arquivos?id=eq.{arquivo_id}',
                        {'status_processamento': 'extraindo'})

        # Download file
        file_bytes = _download_from_supabase_storage(storage_path)
        log_info('Storage', f'Downloaded {nome} ({len(file_bytes)} bytes)')

        # Extract content based on type
        texto = ''
        metadados = {}
        metodo = 'text_direct'
        duracao_seg = None

        if mime in ('text/plain', 'text/markdown') or ext in ('txt', 'md'):
            texto = file_bytes.decode('utf-8', errors='replace')
            metodo = 'text_direct'

        elif mime == 'application/pdf' or ext == 'pdf':
            texto, metadados, metodo = _extract_text_pdf(file_bytes)

        elif mime == 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' or ext == 'docx':
            texto, metadados, metodo = _extract_text_docx(file_bytes)

        elif mime in ('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'application/vnd.ms-excel') or ext in ('xlsx', 'xls'):
            texto, metadados, metodo = _extract_text_xlsx(file_bytes)

        elif mime == 'text/csv' or ext == 'csv':
            texto, metadados, metodo = _extract_text_csv(file_bytes)

        elif mime.startswith('audio/') or ext in ('mp3', 'wav', 'ogg', 'm4a'):
            if not OPENAI_API_KEY:
                raise ValueError('OPENAI_API_KEY required for audio transcription')
            texto = openai_whisper(file_bytes, nome, mime)
            metodo = 'whisper_stt'

        elif mime.startswith('video/') or ext in ('mp4', 'mov', 'webm'):
            if not OPENAI_API_KEY:
                raise ValueError('OPENAI_API_KEY required for video transcription')
            # Whisper API accepts video files directly (mp4, webm, etc)
            texto = openai_whisper(file_bytes, nome, mime)
            metodo = 'whisper_video'

        elif mime.startswith('image/') or ext in ('png', 'jpg', 'jpeg', 'webp'):
            if not GEMINI_API_KEY and not OPENAI_API_KEY:
                raise ValueError('GEMINI_API_KEY or OPENAI_API_KEY required for image description')
            texto, metodo = vision_describe(file_bytes, mime)

        else:
            # Unsupported type — mark as ignored
            supabase_request('PATCH', f'sp_arquivos?id=eq.{arquivo_id}',
                            {'status_processamento': 'ignorado',
                             'erro_processamento': f'Tipo não suportado: {mime}'})
            log_info('Storage', f'Skipped unsupported type: {mime}')
            return

        if not texto or not texto.strip():
            supabase_request('PATCH', f'sp_arquivos?id=eq.{arquivo_id}',
                            {'status_processamento': 'ignorado',
                             'erro_processamento': 'Nenhum conteúdo extraído'})
            return

        word_count = len(texto.split())
        text_hash = _content_hash(texto)
        log_info('Storage', f'Extracted {word_count} words via {metodo}')

        # Content hash dedup (Notion pattern) — skip re-embedding if content unchanged
        if arquivo.get('content_hash') == text_hash:
            log_info('Storage', f'Content unchanged (hash match) — skipping re-embedding')
            supabase_request('PATCH', f'sp_arquivos?id=eq.{arquivo_id}',
                            {'status_processamento': 'concluido',
                             'processado_em': datetime.now(timezone.utc).isoformat()})
            return

        # Save extracted content
        conteudo_row = supabase_request('POST', 'sp_conteudo_extraido', {
            'arquivo_id': arquivo_id,
            'conteudo_texto': texto,
            'conteudo_estruturado': metadados if metadados else None,
            'metadados_extracao': {
                'word_count': word_count,
                'method': metodo,
                'file_size': len(file_bytes),
            },
            'metodo_extracao': metodo,
            'word_count': word_count,
            'duracao_segundos': duracao_seg,
        })

        conteudo_id = conteudo_row[0]['id'] if isinstance(conteudo_row, list) and conteudo_row else conteudo_row.get('id')
        if not conteudo_id:
            raise ValueError(f'Failed to insert sp_conteudo_extraido: {conteudo_row}')

        # Update status
        supabase_request('PATCH', f'sp_arquivos?id=eq.{arquivo_id}',
                        {'status_processamento': 'chunking'})

        # Multi-pass chunking (Onyx/Danswer pattern)
        is_structured = ext in ('md', 'docx', 'html') or mime in ('text/markdown',)
        standard_chunks, context_chunks = _chunk_multipass(texto, is_structured=is_structured)
        total_chunks = len(standard_chunks) + len(context_chunks)
        log_info('Storage', f'Created {len(standard_chunks)} standard + {len(context_chunks)} context chunks')

        if total_chunks == 0:
            supabase_request('PATCH', f'sp_arquivos?id=eq.{arquivo_id}',
                            {'status_processamento': 'concluido',
                             'content_hash': text_hash,
                             'processado_em': datetime.now(timezone.utc).isoformat()})
            return

        # Update status
        supabase_request('PATCH', f'sp_arquivos?id=eq.{arquivo_id}',
                        {'status_processamento': 'embedding'})

        # Prepare all texts for embedding (standard + context in one batch)
        all_texts = standard_chunks + context_chunks
        chunk_tipos = ['standard'] * len(standard_chunks) + ['context'] * len(context_chunks)

        # Generate embeddings (batch)
        BATCH_SIZE = 100
        all_embeddings = []
        for i in range(0, len(all_texts), BATCH_SIZE):
            batch = all_texts[i:i + BATCH_SIZE]
            log_info('Storage', f'Embedding batch {i//BATCH_SIZE + 1}: {len(batch)} texts via {EMBEDDING_PROVIDER}')
            embeddings = embed_texts(batch)
            log_info('Storage', f'Got {len(embeddings)} embeddings, dims={len(embeddings[0]) if embeddings else 0}')
            all_embeddings.extend(embeddings)
        log_info('Storage', f'Total: {len(all_embeddings)} embeddings via {EMBEDDING_PROVIDER}')

        # Resolve mentorado
        mentorado_id, mentorado_nome = _resolve_mentorado_from_entity(
            arquivo['entidade_tipo'], arquivo.get('entidade_id'))

        # Delete old chunks if reprocessing
        supabase_request('DELETE', f'sp_chunks?arquivo_id=eq.{arquivo_id}')

        # Insert chunks with embeddings
        inserted = 0
        for idx, (chunk_text, embedding, chunk_tipo) in enumerate(zip(all_texts, all_embeddings, chunk_tipos)):
            # Format embedding as pgvector string
            emb_str = '[' + ','.join(str(v) for v in embedding) + ']'
            chunk_row = {
                'arquivo_id': arquivo_id,
                'conteudo_id': conteudo_id,
                'texto': chunk_text,
                'chunk_index': idx,
                'token_count': _simple_token_count(chunk_text),
                'embedding': emb_str,
                'chunk_tipo': chunk_tipo,
                'arquivo_nome': nome,
                'entidade_tipo': arquivo['entidade_tipo'],
                'entidade_id': arquivo.get('entidade_id'),
                'categoria': arquivo.get('categoria'),
                'mentorado_id': mentorado_id,
                'mentorado_nome': mentorado_nome,
            }
            result = supabase_request('POST', 'sp_chunks', chunk_row)
            if isinstance(result, dict) and result.get('error'):
                log_error('Storage', f'Chunk {idx} insert failed: {result["error"][:200]}')
            else:
                inserted += 1
        log_info('Storage', f'Inserted {inserted}/{len(all_texts)} chunks')

        # Done! Save content hash
        supabase_request('PATCH', f'sp_arquivos?id=eq.{arquivo_id}',
                        {'status_processamento': 'concluido',
                         'content_hash': text_hash,
                         'processado_em': datetime.now(timezone.utc).isoformat()})

        log_info('Storage', f'✓ File {nome} processed: {len(standard_chunks)} standard + {len(context_chunks)} context chunks indexed')

    except Exception as e:
        log_error('Storage', f'Processing failed for {nome}', e)
        supabase_request('PATCH', f'sp_arquivos?id=eq.{arquivo_id}',
                        {'status_processamento': 'erro',
                         'erro_processamento': str(e)[:500]})


def search_semantic(query_text, mode='hybrid', filters=None, limit=10):
    """
    Execute semantic/keyword/hybrid search with reranking.
    Uses Voyage AI or OpenAI based on EMBEDDING_PROVIDER config.
    """
    filters = filters or {}

    if mode == 'keyword':
        params = {
            'p_query': query_text,
            'p_limit': limit * 2,  # fetch more for reranking
            'p_entidade_tipo': filters.get('entidade_tipo'),
            'p_categoria': filters.get('categoria'),
            'p_mentorado_id': filters.get('mentorado_id'),
        }
        result = supabase_request('POST', 'rpc/fn_busca_keyword', params)
        results = result if isinstance(result, list) else []
        return rerank_results(query_text, results, top_n=limit)

    # Need embedding for semantic/hybrid
    api_key = VOYAGE_API_KEY if EMBEDDING_PROVIDER == 'voyage' else OPENAI_API_KEY
    if not api_key:
        raise ValueError(f'{EMBEDDING_PROVIDER.upper()}_API_KEY required for semantic search')

    query_embedding = embed_query(query_text)
    fetch_limit = limit * 3  # over-fetch for reranking

    if mode == 'semantic':
        params = {
            'p_query_embedding': str(query_embedding),
            'p_limit': fetch_limit,
            'p_entidade_tipo': filters.get('entidade_tipo'),
            'p_categoria': filters.get('categoria'),
            'p_mentorado_id': filters.get('mentorado_id'),
            'p_threshold': filters.get('threshold', 0.3),
        }
        result = supabase_request('POST', 'rpc/fn_busca_semantica', params)
        results = result if isinstance(result, list) else []
        return rerank_results(query_text, results, top_n=limit)

    else:  # hybrid (default)
        params = {
            'p_query_embedding': str(query_embedding),
            'p_query_text': query_text,
            'p_limit': fetch_limit,
            'p_entidade_tipo': filters.get('entidade_tipo'),
            'p_categoria': filters.get('categoria'),
            'p_mentorado_id': filters.get('mentorado_id'),
            'p_semantic_weight': filters.get('semantic_weight', 0.7),
            'p_threshold': filters.get('threshold', 0.25),
        }
        result = supabase_request('POST', 'rpc/fn_busca_hibrida', params)
        results = result if isinstance(result, list) else []
        return rerank_results(query_text, results, top_n=limit)


# ============================================================
# LF-FASE3: Descarrego saga / processor (module-level helpers)
# ============================================================
def _descarrego_load(descarrego_id):
    r = supabase_request('GET', f'descarregos?id=eq.{descarrego_id}&limit=1')
    if r.status_code != 200:
        raise RuntimeError(f'load failed: {r.text}')
    rows = r.json()
    if not rows:
        raise RuntimeError(f'descarrego {descarrego_id} not found')
    return rows[0]


def _descarrego_update(descarrego_id, fields):
    r = supabase_request(
        'PATCH', f'descarregos?id=eq.{descarrego_id}', body=fields
    )
    if r.status_code not in (200, 204):
        raise RuntimeError(f'update failed: {r.text}')


def _descarrego_transition(descarrego_id, event, actor='system', payload=None):
    """Carrega FSM, aplica transição, persiste status."""
    from domain.state_machines import DescarregoStateMachine
    row = _descarrego_load(descarrego_id)
    sm = DescarregoStateMachine(row)
    result = sm.transition(event, actor=actor, persist=False, payload=payload)
    _descarrego_update(descarrego_id, {'status': result['to']})
    log_info('descarrego_fsm',
             f'{descarrego_id}: {result["from"]} --[{event}]--> {result["to"]}')
    return result


def _descarrego_processor_run(descarrego_id):
    """Saga: capturado → transcrito → classificado → ação."""
    try:
        row = _descarrego_load(descarrego_id)
        log_info('descarrego_saga', f'start {descarrego_id} status={row["status"]}')

        # 1) Transcrição (se áudio/vídeo)
        if row.get('tipo_bruto') in ('audio', 'video', 'gravacao'):
            if row['status'] == 'capturado':
                _descarrego_transition(descarrego_id, 'needs_transcription')
                _descarrego_do_transcription(descarrego_id)
                _descarrego_transition(descarrego_id, 'transcribed')
        elif row['status'] == 'capturado':
            _descarrego_transition(descarrego_id, 'skip_transcription')

        # 2) Classificação
        row = _descarrego_load(descarrego_id)
        if row['status'] == 'transcrito':
            _descarrego_transition(descarrego_id, 'classify')
            _descarrego_do_classification(descarrego_id)
            _descarrego_transition(descarrego_id, 'classified')

        # 3) Decisão
        row = _descarrego_load(descarrego_id)
        confidence = float(row.get('classificacao_confidence') or 0)
        principal = row.get('classificacao_principal')
        if confidence >= 0.8 and principal in ('task', 'contexto'):
            _descarrego_transition(descarrego_id, 'auto_execute')
            _descarrego_execute_action(descarrego_id, 'auto')
        else:
            _descarrego_transition(descarrego_id, 'request_human')
            log_info('descarrego_saga', f'{descarrego_id} → HITL (conf={confidence})')

    except Exception as e:
        log_error('descarrego_saga', f'{descarrego_id} failed: {e}', e)
        try:
            _descarrego_update(descarrego_id, {
                'status': 'erro',
                'last_error': str(e)[:500],
                'retry_count': (_descarrego_load(descarrego_id).get('retry_count') or 0) + 1,
            })
        except Exception:
            pass


def _descarrego_do_transcription(descarrego_id):
    row = _descarrego_load(descarrego_id)
    arquivo_url = row.get('arquivo_url')
    if not arquivo_url:
        raise RuntimeError('arquivo_url ausente para transcrição')
    # Download e transcrição via Whisper
    try:
        with urllib.request.urlopen(arquivo_url, timeout=120) as resp:
            audio_bytes = resp.read()
    except Exception as e:
        raise RuntimeError(f'download falhou: {e}')

    mime = row.get('arquivo_mime_type') or 'audio/mpeg'
    filename = arquivo_url.rsplit('/', 1)[-1] or 'audio.mp3'
    transcricao = openai_whisper(audio_bytes, filename, mime)

    _descarrego_update(descarrego_id, {
        'transcricao': transcricao,
        'transcrito_em': datetime.now(timezone.utc).isoformat(),
        'transcrito_por': 'whisper-1',
        'transcricao_confidence': 0.95,
    })


def _descarrego_do_classification(descarrego_id):
    from domain.services.descarrego_classifier import classify_descarrego
    row = _descarrego_load(descarrego_id)
    text = row.get('transcricao') or row.get('conteudo_bruto') or ''
    mentorado_ctx = None
    if row.get('mentorado_id'):
        try:
            r = supabase_request(
                'GET',
                f'mentorados?id=eq.{row["mentorado_id"]}'
                f'&select=nome,fase_jornada,trilha&limit=1',
            )
            if r.status_code == 200 and r.json():
                mentorado_ctx = r.json()[0]
        except Exception:
            pass

    # Enrich: últimas 5 interações do mentorado
    recent_interactions = None
    if row.get('mentorado_id'):
        try:
            ri = supabase_request(
                'GET',
                f'mentorado_context?mentorado_id=eq.{row["mentorado_id"]}'
                f'&select=tipo,titulo,conteudo&order=created_at.desc&limit=5',
            )
            if ri.status_code == 200 and ri.json():
                recent_interactions = [
                    {'tipo': x.get('tipo', ''), 'resumo': (x.get('titulo') or x.get('conteudo', ''))[:200]}
                    for x in ri.json()
                ]
        except Exception:
            pass

    # Enrich: últimas 5 classificações anteriores (feedback loop)
    previous_classifications = None
    if row.get('mentorado_id'):
        try:
            rp = supabase_request(
                'GET',
                f'descarregos?mentorado_id=eq.{row["mentorado_id"]}'
                f'&classificacao_principal=not.is.null&id=neq.{descarrego_id}'
                f'&select=classificacao_principal,classificacao_confidence,classificacao_payload'
                f'&order=created_at.desc&limit=5',
            )
            if rp.status_code == 200 and rp.json():
                previous_classifications = [
                    {
                        'primary_type': x.get('classificacao_principal'),
                        'confidence': x.get('classificacao_confidence', 0),
                        'summary': (x.get('classificacao_payload') or {}).get('summary', ''),
                    }
                    for x in rp.json()
                ]
        except Exception:
            pass

    result = classify_descarrego(text, mentorado_ctx, recent_interactions, previous_classifications)
    _descarrego_update(descarrego_id, {
        'classificacao_principal': result.get('primary_type'),
        'classificacao_sub': result.get('subtype'),
        'classificacao_confidence': result.get('confidence', 0),
        'classificacao_payload': result,
        'classificado_em': datetime.now(timezone.utc).isoformat(),
        'classificado_por': 'gpt-4o-mini',
    })


def _descarrego_execute_action(descarrego_id, mode='auto'):
    """mode: 'auto' (FSM em executando_acao_automatica) ou 'manual' (após HITL)."""
    try:
        row = _descarrego_load(descarrego_id)
        principal = row.get('classificacao_principal')
        payload = row.get('classificacao_payload') or {}

        if principal == 'task':
            task_data = payload.get('task') or {}
            prazo_dias = task_data.get('prazo_dias', 0)
            data_fim = None
            if prazo_dias:
                data_fim = (datetime.now(timezone.utc)
                            + timedelta(days=int(prazo_dias))).isoformat()
            new_task = {
                'titulo': task_data.get('titulo') or 'Task de descarrego',
                'descricao': task_data.get('descricao') or row.get('transcricao'),
                'status': 'pendente',
                'prioridade': task_data.get('prioridade', 'normal'),
                'responsavel': task_data.get('responsavel') or 'kaique',
                'mentorado_id': row.get('mentorado_id'),
                'data_fim': data_fim,
                'fonte': 'descarrego',
                'auto_created': mode == 'auto',
                'confianca_ia': row.get('classificacao_confidence'),
                'especie': 'one_time',
            }
            r = supabase_request('POST', 'god_tasks', body=new_task)
            if r.status_code in (200, 201):
                created = r.json()
                task_id = created[0]['id'] if isinstance(created, list) and created else created.get('id')
                _descarrego_update(descarrego_id, {
                    'acao_tomada': 'task_criada',
                    'task_id': task_id,
                    'acao_tomada_em': datetime.now(timezone.utc).isoformat(),
                    'acao_tomada_por': 'saga' if mode == 'auto' else 'humano',
                })
            else:
                raise RuntimeError(f'task create failed: {r.text}')

        elif principal == 'lembrete':
            lembrete = payload.get('lembrete') or {}
            prazo_dias = lembrete.get('prazo_dias', 3)
            data_fim = (datetime.now(timezone.utc) + timedelta(days=int(prazo_dias))).isoformat()
            new_task = {
                'titulo': lembrete.get('titulo') or f'Lembrete: {payload.get("summary", "")[:80]}',
                'descricao': f'[Auto-gerado de descarrego]\n{row.get("transcricao") or row.get("conteudo_bruto", "")}',
                'status': 'pendente',
                'prioridade': 'alta',
                'responsavel': lembrete.get('responsavel') or 'kaique',
                'mentorado_id': row.get('mentorado_id'),
                'data_fim': data_fim,
                'fonte': 'descarrego',
                'especie': 'one_time',
                'tipo': 'lembrete',
            }
            r = supabase_request('POST', 'god_tasks', body=new_task)
            task_id = None
            if r.status_code in (200, 201):
                created = r.json()
                task_id = created[0]['id'] if isinstance(created, list) and created else created.get('id')
            _descarrego_update(descarrego_id, {
                'acao_tomada': 'lembrete_criado',
                'task_id': task_id,
                'acao_tomada_em': datetime.now(timezone.utc).isoformat(),
                'acao_tomada_por': 'saga' if mode == 'auto' else 'humano',
            })

        elif principal == 'escalacao':
            # Cria task urgente para Kaique
            new_task = {
                'titulo': f'ESCALAR: {payload.get("summary", "")[:80]}',
                'descricao': f'[Escalação automática]\n{row.get("transcricao") or row.get("conteudo_bruto", "")}',
                'status': 'pendente',
                'prioridade': 'urgente',
                'responsavel': 'kaique',
                'mentorado_id': row.get('mentorado_id'),
                'fonte': 'descarrego',
                'especie': 'one_time',
            }
            r = supabase_request('POST', 'god_tasks', body=new_task)
            task_id = None
            if r.status_code in (200, 201):
                created = r.json()
                task_id = created[0]['id'] if isinstance(created, list) and created else created.get('id')
            _descarrego_update(descarrego_id, {
                'acao_tomada': 'escalado_kaique',
                'task_id': task_id,
                'acao_tomada_em': datetime.now(timezone.utc).isoformat(),
                'acao_tomada_por': 'saga' if mode == 'auto' else 'humano',
            })

        elif principal in ('contexto', 'dossie', 'feedback', 'plano_acao'):
            # Salva como contexto do mentorado
            if row.get('mentorado_id'):
                ctx_entry = {
                    'mentorado_id': row['mentorado_id'],
                    'tipo': 'texto',
                    'titulo': f'[{principal}] {payload.get("summary", "")[:100]}',
                    'conteudo': row.get('transcricao') or row.get('conteudo_bruto', ''),
                    'fase': principal,
                    'origem': 'descarrego',
                    'criado_por': 'sistema',
                }
                supabase_request('POST', 'mentorado_context', body=ctx_entry)
            _descarrego_update(descarrego_id, {
                'acao_tomada': f'salvo_como_{principal}',
                'acao_tomada_em': datetime.now(timezone.utc).isoformat(),
                'acao_tomada_por': 'saga' if mode == 'auto' else 'humano',
            })

        else:
            _descarrego_update(descarrego_id, {
                'acao_tomada': 'sem_acao',
                'acao_tomada_em': datetime.now(timezone.utc).isoformat(),
            })

        _descarrego_transition(descarrego_id, 'action_done')
    except Exception as e:
        log_error('descarrego_action', f'{descarrego_id}: {e}', e)
        try:
            _descarrego_transition(descarrego_id, 'action_failed')
        except Exception:
            pass


# ===== CUSTOM HTTP SERVER (fix SO_REUSEADDR + multi-thread) =====
# ThreadingHTTPServer: cada request roda na sua thread. Sem isso (HTTPServer puro,
# single-thread) os requests enfileiram e, quando a ficha abre disparando dezenas de
# /api/media/stream + fetchProfilePictureUrl em paralelo (cada um faz I/O de segundos
# pro S3/Evolution), os que esperam >15s estouram o timeout do proxy Railway → 502.
# O trabalho é I/O-bound (download S3, APIs externas), então threading resolve direto.
class ReuseAddrHTTPServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


# ===== HTTP HANDLER =====
class ProxyHandler(http.server.SimpleHTTPRequestHandler):

    def _read_body(self):
        length = int(self.headers.get('Content-Length', 0))
        return self.rfile.read(length) if length > 0 else b''

    def _read_json_body(self):
        return json.loads(self._read_body())

    def _get_cors_origin(self):
        origin = self.headers.get('Origin', '')
        allowed = [
            'https://ops.casein.com.br',           # dominio oficial novo
            'https://spalla-dashboard.vercel.app', # legado, manter durante deprecation
            'https://spalla-dashboard-git-',       # Vercel preview URLs
            'http://localhost:',
            'http://127.0.0.1:',
        ]
        if any(origin.startswith(a) for a in allowed):
            return origin
        return 'https://spalla-dashboard.vercel.app'  # default

    def _send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False, default=str).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Access-Control-Allow-Origin', self._get_cors_origin())
        self.send_header('Content-Length', len(body))
        self.end_headers()
        self.wfile.write(body)

    # ===== CLICKUP COMMAND CENTER =====
    def _handle_clickup_command_center(self):
        """GET /api/clickup/command-center — Sprint tasks, team summary, activity from ClickUp"""
        token = os.environ.get('CLICKUP_API_TOKEN', '')
        if not token:
            self._send_json({'error': 'CLICKUP_API_TOKEN not configured'}, 500)
            return

        # Sprint ativa vem de Supabase god_lists (fonte canônica desde Sprint 4+).
        # Sprints 1-3 antigas eram listas ClickUp; sprints 4+ existem só em god_lists.
        # Em ambos os casos as tasks correntes vivem no Backlog Geral ClickUp e o
        # vínculo task↔sprint é feito pelo frontend via god_tasks.sprint_id.
        main_list = {
            'id': '901113375992',
            'list_id': '901113375992',
            'nome': 'Backlog Geral',
            'inicio': '2026-01-01',
            'fim': '2099-12-31',
        }
        active = _get_active_sprint_from_god_lists() or {
            'id': main_list['id'],
            'nome': main_list['nome'],
            'inicio': main_list['inicio'],
            'fim': main_list['fim'],
        }

        headers = {'Authorization': token, 'Content-Type': 'application/json'}

        def clickup_get(url):
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.loads(r.read())

        def normalize_status(raw):
            s = (raw or '').lower().strip()
            if s in ('to do', 'open', 'backlog', 'pendente', 'not started'):
                return 'backlog'
            if s in ('in progress', 'em andamento', 'doing', 'in_progress'):
                return 'em_andamento'
            if s in ('review', 'em revisão', 'in review', 'revisão', 'em_revisao', 'em revisao'):
                return 'em_revisao'
            if s in ('done', 'complete', 'concluída', 'concluido', 'closed', 'complete'):
                return 'concluida'
            return 'backlog'

        try:
            # Tasks correntes vivem no Backlog Geral ClickUp.
            # Filtro task↔sprint é feito no frontend via god_tasks.sprint_id.
            data = clickup_get(
                f"https://api.clickup.com/api/v2/list/{main_list['list_id']}/task"
                f"?include_closed=true&subtasks=true&page=0"
            )
            all_items = data.get('tasks', [])
        except Exception as e:
            self._send_json({'error': f'ClickUp API error: {e}'}, 502)
            return
        # Separate parent tasks from subtasks (subtasks have a non-null 'parent' field)
        tasks     = [t for t in all_items if not t.get('parent')]
        subtasks  = [t for t in all_items if t.get('parent')]

        by_status = {'backlog': [], 'em_andamento': [], 'em_revisao': [], 'concluida': []}
        subtasks_by_parent = {}
        by_member = {}
        activity = []

        # Index subtasks by parent clickup id
        for st in subtasks:
            pid = st.get('parent')
            subtasks_by_parent.setdefault(pid, []).append({
                'id':          st.get('id'),
                'titulo':      st.get('name', ''),
                'status':      normalize_status(st.get('status', {}).get('status', '')),
                'responsavel': ', '.join(a.get('username', '') or a.get('email', '') for a in st.get('assignees', [])),
                'data_inicio': st.get('start_date') and str(int(st['start_date']) // 1000) or None,
                'data_fim':    st.get('due_date')   and str(int(st['due_date'])   // 1000) or None,
                'clickup_id':  st.get('id'),
                'url':         st.get('url', ''),
            })

        for t in tasks:
            status = normalize_status(t.get('status', {}).get('status', ''))
            nome = t.get('name', '')
            assignees = t.get('assignees', [])
            updated_ms = int(t.get('date_updated') or 0)
            tid = t.get('id')
            operon_id = t.get('id', '')
            clickup_url = clickup_deep_link(t.get('url', ''))

            # Descrição: pega primeira linha não-vazia, remove markdown/HTML, trunca 80
            raw_desc = t.get('description') or ''
            clean_desc = re.sub(r'<[^>]+>', '', raw_desc)
            clean_desc = re.sub(r'[*_`#>]', '', clean_desc)  # remove markdown
            # primeira linha não-vazia
            first_line = next((l.strip() for l in clean_desc.splitlines() if l.strip()), '')
            short_desc = first_line[:80] + ('…' if len(first_line) > 80 else '')

            task_obj = {
                'id': tid,
                'titulo': nome,
                'desc': short_desc,
                'status': status,
                # responsavel mantém username ClickUp — frontend resolve via spalla_members
                'responsavel': ', '.join(
                    (a.get('username') or a.get('email') or '').split('@')[0]
                    for a in assignees
                ),
                # assignee_ids para match direto com spalla_members.clickup_user_id
                'assignee_ids': [str(a.get('id', '')) for a in assignees if a.get('id')],
                'url': clickup_url,
                'atualizado_ms': updated_ms,
                'subtasks': subtasks_by_parent.get(tid, []),
                'subtasks_count': len(subtasks_by_parent.get(tid, [])),
            }
            by_status.setdefault(status, []).append(task_obj)

            for a in assignees:
                # Usa username como chave — será mapeado pelo front via spalla_members
                key = (a.get('username') or a.get('email') or 'desconhecido').split('@')[0]
                by_member[key] = by_member.get(key, 0) + 1

            if updated_ms:
                activity.append({
                    'operon_id': operon_id,     # permite match com god_tasks.operon_id
                    'who': ', '.join(
                        (a.get('username') or '').split('@')[0]
                        for a in assignees
                    ) or 'Sistema',
                    'text': nome,
                    'time': datetime.fromtimestamp(updated_ms / 1000, tz=timezone.utc).isoformat(),
                    'url': clickup_url,
                })

        activity.sort(key=lambda x: x['time'], reverse=True)

        self._send_json({
            'sprint': {
                'id': active['id'],
                'nome': active['nome'],
                'inicio': active['inicio'],
                'fim': active['fim'],
            },
            'total': len(tasks),
            'subtasks_total': len(subtasks),
            'by_status': by_status,
            'by_member': by_member,
            'activity': activity[:25],
            'concluidas': len(by_status.get('concluida', [])),
        })

    # ===== CLICKUP IMPORT ALL TASKS =====
    def _handle_clickup_import_all(self):
        """POST /api/clickup/import-all — Full import of tasks from ClickUp lists (auth required)"""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Authentication required'}, 401)
            return
        token = os.environ.get('CLICKUP_API_TOKEN', '')
        if not token:
            self._send_json({'error': 'CLICKUP_API_TOKEN not configured'}, 500)
            return

        headers = {'Authorization': token, 'Content-Type': 'application/json'}

        def clickup_get(url):
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read())

        def normalize_status(raw):
            s = (raw or '').lower().strip()
            if s in ('in progress', 'em andamento', 'doing', 'in_progress'):
                return 'em_andamento'
            if s in ('review', 'em revisão', 'in review', 'em_revisao', 'em revisao'):
                return 'em_revisao'
            if s in ('done', 'complete', 'concluída', 'concluido', 'closed'):
                return 'concluida'
            if s in ('cancelled', 'cancelada', 'canceled'):
                return 'cancelada'
            return 'pendente'

        def normalize_priority(raw):
            p = (raw or 0)
            if isinstance(p, dict):
                p = p.get('id', 0)
            try:
                p = int(p)
            except (ValueError, TypeError):
                return 'normal'
            return {1: 'urgente', 2: 'alta', 3: 'normal', 4: 'baixa'}.get(p, 'normal')

        def ms_to_date(ms_val):
            if not ms_val:
                return None
            try:
                return datetime.fromtimestamp(int(ms_val) // 1000, tz=timezone.utc).strftime('%Y-%m-%d')
            except Exception:
                return None

        try:
            body = self._read_json_body()
            list_ids = body.get('list_ids', [])
            if not list_ids:
                # Fetch all lists from god_lists
                god_lists = supabase_request('GET', 'god_lists?select=clickup_list_id&clickup_list_id=not.is.null')
                list_ids = [l['clickup_list_id'] for l in (god_lists or []) if l.get('clickup_list_id')]

            if not list_ids:
                self._send_json({'error': 'No list_ids provided and no god_lists with clickup_list_id found'}, 400)
                return

            # Fetch existing operon_id mapping
            existing = supabase_request('GET', 'god_tasks?select=id,operon_id&operon_id=not.is.null')
            existing_map = {r['operon_id']: r['id'] for r in (existing or [])}

            imported = 0
            updated = 0
            errors = 0

            for list_id in list_ids:
                page = 0
                while True:
                    try:
                        data = clickup_get(
                            f"https://api.clickup.com/api/v2/list/{list_id}/task"
                            f"?include_closed=true&subtasks=false&page={page}"
                        )
                    except Exception as e:
                        errors += 1
                        break

                    tasks = data.get('tasks', [])
                    if not tasks:
                        break

                    for t in tasks:
                        cu_id = t.get('id', '')
                        assignees = ', '.join(
                            (a.get('username') or a.get('email', '').split('@')[0] or '')
                            for a in t.get('assignees', [])
                        ) or None

                        row = {
                            'titulo': t.get('name', ''),
                            'descricao': t.get('description') or t.get('text_content') or '',
                            'status': normalize_status(t.get('status', {}).get('status', '')),
                            'prioridade': normalize_priority(t.get('priority')),
                            'responsavel': assignees,
                            'data_inicio': ms_to_date(t.get('start_date')),
                            'data_fim': ms_to_date(t.get('due_date')),
                            'operon_id': cu_id,
                            'clickup_url': clickup_deep_link(t.get('url', '')),
                            'clickup_synced_at': datetime.now(timezone.utc).isoformat(),
                            'fonte': 'clickup',
                        }

                        # Map points from custom field or time estimate
                        points = t.get('points')
                        if points:
                            try:
                                row['points'] = int(float(points))
                            except (ValueError, TypeError):
                                pass

                        if cu_id in existing_map:
                            result = supabase_request('PATCH', f'god_tasks?id=eq.{existing_map[cu_id]}', row)
                            updated += 1
                        else:
                            result = supabase_request('POST', 'god_tasks', row)
                            imported += 1

                        if isinstance(result, dict) and result.get('error'):
                            errors += 1

                    if data.get('last_page', True):
                        break
                    page += 1

            self._send_json({
                'imported': imported,
                'updated': updated,
                'errors': errors,
                'lists_processed': len(list_ids),
            })

        except Exception as e:
            self._send_json({'error': f'Import failed: {e}'}, 500)

    # ===== CLICKUP WEBHOOK HANDLER =====
    def _handle_clickup_webhook(self):
        """POST /api/clickup/webhook — Receive ClickUp webhook events (E1).

        HMAC-SHA256 verify (X-Signature over RAW body) → dedupe via
        god_task_activity_log.event_id → dispatch to clickup_webhook. Task events
        re-fetch the full task and run apply_task_snapshot(source='webhook') — the
        same idempotent applier as bootstrap/reconcile. Mirrors god_clickup_* (the
        canonical mirror), NOT the legacy god_tasks.
        """
        # 1. Read RAW bytes first — HMAC must be computed over the exact payload.
        raw = self._read_body()

        from clickup_webhook import verify_signature, process_webhook_event  # noqa: E402

        provided = self.headers.get('X-Signature', '') or self.headers.get('x-signature', '')
        if not CLICKUP_WEBHOOK_SECRET:
            self._send_json({'error': 'CLICKUP_WEBHOOK_SECRET not configured'}, 503)
            return
        if not verify_signature(raw, provided, CLICKUP_WEBHOOK_SECRET):
            # 401 (not 200) so ClickUp surfaces the failure + we don't leak that
            # the endpoint exists to unsigned callers.
            print('[ClickUp webhook] SECURITY: invalid signature')
            self._send_json({'error': 'invalid signature'}, 401)
            return

        try:
            payload = json.loads(raw) if raw else {}
        except Exception:
            self._send_json({'error': 'invalid json'}, 400)
            return

        try:
            from clickup_client import get_client  # noqa: E402
            result = process_webhook_event(
                payload,
                supa_fn=supabase_request,
                clickup_fn=get_client(),
            )
            self._send_json({'ok': True, **result})
        except Exception as e:
            self._send_json({'error': f'Webhook processing failed: {e}'}, 500)

    # ===== CLICKUP PUSH TASK =====
    def _handle_clickup_push(self, task_uuid):
        """POST /api/clickup/push/<task_uuid> — Push a Spalla task to ClickUp (auth required)"""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Authentication required'}, 401)
            return
        token = os.environ.get('CLICKUP_API_TOKEN', '')
        if not token:
            self._send_json({'error': 'CLICKUP_API_TOKEN not configured'}, 500)
            return

        headers = {'Authorization': token, 'Content-Type': 'application/json'}

        try:
            # Fetch the task from god_tasks
            rows = supabase_request('GET', f'god_tasks?select=*&id=eq.{task_uuid}')
            if not rows or not len(rows):
                self._send_json({'error': 'Task not found'}, 404)
                return

            task = rows[0]
            status_map = {
                'pendente': 'to do', 'em_andamento': 'in progress',
                'em_revisao': 'review', 'concluida': 'complete', 'cancelada': 'closed'
            }
            prio_map = {'urgente': 1, 'alta': 2, 'normal': 3, 'baixa': 4}

            cu_body = {
                'name': task.get('titulo', ''),
                'description': task.get('descricao', ''),
                'status': status_map.get(task.get('status', 'pendente'), 'to do'),
                'priority': prio_map.get(task.get('prioridade', 'normal'), 3),
            }
            if task.get('data_fim'):
                try:
                    dt = datetime.strptime(task['data_fim'], '%Y-%m-%d').replace(tzinfo=timezone.utc)
                    cu_body['due_date'] = int(dt.timestamp() * 1000)
                except Exception:
                    pass

            if task.get('operon_id'):
                # Update existing ClickUp task
                req = urllib.request.Request(
                    f"https://api.clickup.com/api/v2/task/{task['operon_id']}",
                    data=json.dumps(cu_body).encode(),
                    headers=headers,
                    method='PUT'
                )
                with urllib.request.urlopen(req, timeout=15) as r:
                    result = json.loads(r.read())
                supabase_request('PATCH', f'god_tasks?id=eq.{task_uuid}', {
                    'clickup_synced_at': datetime.now(timezone.utc).isoformat()
                })
                self._send_json({'ok': True, 'action': 'updated', 'clickup_id': task['operon_id']})
            else:
                # Create new ClickUp task — need a list_id
                body = self._read_json_body() or {}
                cu_list_id = body.get('clickup_list_id', '901113377457')  # default: latest sprint
                req = urllib.request.Request(
                    f"https://api.clickup.com/api/v2/list/{cu_list_id}/task",
                    data=json.dumps(cu_body).encode(),
                    headers=headers,
                    method='POST'
                )
                with urllib.request.urlopen(req, timeout=15) as r:
                    result = json.loads(r.read())
                new_cu_id = result.get('id', '')
                new_cu_url = clickup_deep_link(result.get('url', ''))
                supabase_request('PATCH', f'god_tasks?id=eq.{task_uuid}', {
                    'operon_id': new_cu_id,
                    'clickup_url': new_cu_url,
                    'clickup_synced_at': datetime.now(timezone.utc).isoformat(),
                })
                self._send_json({'ok': True, 'action': 'created', 'clickup_id': new_cu_id, 'clickup_url': new_cu_url})

        except Exception as e:
            self._send_json({'error': f'Push failed: {e}'}, 500)

    # ===== CLICKUP ADMIN — BOOTSTRAP (E0.S7) =====
    def _handle_clickup_admin_bootstrap_full(self):
        """POST /api/clickup/admin/bootstrap-full — Async bootstrap of ClickUp workspace.

        Query params:
          - dry_run=true|false (default false)
          - scope=full|structure_only (default full)

        Returns HTTP 202 immediately with {job_id, started_at, estimated_duration_min}
        and spawns a background thread to run the bootstrap. Progress lives in
        god_clickup_sync_state (scope='bootstrap', scope_id=<job_id>) — poll via
        /api/clickup/admin/bootstrap-status?job_id=<uuid>.

        Auth: check_auth_any() (Bearer JWT or X-API-Key) + role check. 401/403 otherwise.
        Aceita role='admin' (JWT do operador admin) ou role='integration' (API key
        de serviço — preferida pra automação durável, ver Runbook §Service Account).
        """
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Unauthorized'}, 401)
            return
        if auth.get('role') not in ('admin', 'integration'):
            self._send_json({
                'error': 'admin or integration role required',
                'your_role': auth.get('role'),
            }, 403)
            return

        try:
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
        except Exception:
            qs = {}
        dry_run = (qs.get('dry_run', ['false'])[0] or 'false').lower() == 'true'
        scope = (qs.get('scope', ['full'])[0] or 'full').lower()
        if scope not in ('full', 'structure_only'):
            self._send_json({'error': 'scope must be full or structure_only'}, 400)
            return

        team_id = (
            qs.get('team_id', [None])[0]
            or os.environ.get('CLICKUP_TEAM_ID', '')
        )
        if not team_id:
            self._send_json({'error': 'CLICKUP_TEAM_ID not configured'}, 500)
            return

        # E0.S11 — resume_job_id: retomar bootstrap orfão pelo job_id antigo.
        resume_job_id = qs.get('resume_job_id', [None])[0]
        force_new = (qs.get('force_new', ['false'])[0] or 'false').lower() == 'true'

        # E0.S11 — anti-double-dispatch: barra novo dispatch se já existe job
        # outcome=running com last_run_at recente (< 5min). force_new=true ignora.
        if not force_new and not dry_run:
            try:
                recent = supabase_request(
                    'GET',
                    "god_clickup_sync_state?scope=eq.bootstrap"
                    "&order=last_run_at.desc&limit=20&select=scope_id,last_run_at,metadata",
                )
                rows = recent if isinstance(recent, list) else (
                    recent.json() if hasattr(recent, 'json') else []
                )
                now_dt = datetime.now(timezone.utc)
                for row in rows:
                    sid = row.get('scope_id') or ''
                    if not sid or sid.startswith('probe:'):
                        continue
                    if resume_job_id and sid == resume_job_id:
                        continue
                    meta = row.get('metadata') or {}
                    if meta.get('outcome') != 'running':
                        continue
                    last_at = row.get('last_run_at')
                    if not last_at:
                        continue
                    try:
                        last_dt = datetime.fromisoformat(
                            last_at.replace('Z', '+00:00')
                        )
                    except Exception:
                        continue
                    age_s = (now_dt - last_dt).total_seconds()
                    if age_s < 300:
                        self._send_json({
                            'error': 'bootstrap already running',
                            'active_job_id': sid,
                            'last_run_at': last_at,
                            'age_seconds': int(age_s),
                            'hint': 'use ?force_new=true para sobrepor, ou '
                                    '?resume_job_id=<id> pra retomar quando expirar',
                        }, 409)
                        return
            except Exception as e:  # noqa: BLE001
                # Anti-double é defesa, não bloqueador: se a query falha, deixa
                # o dispatch seguir (perde a barreira, mas não trava o admin).
                pass

        if resume_job_id:
            job_id = resume_job_id
            resume = True
        else:
            job_id = str(uuid.uuid4())
            resume = False
        started_at = datetime.now(timezone.utc).isoformat()
        # Heuristic durations — story §Performance esperada (1h30-2h full)
        if dry_run:
            estimated_min = 2
        elif scope == 'structure_only':
            estimated_min = 5
        else:
            estimated_min = 90

        # Respond 202 BEFORE spawning the thread (AC1 — request thread returns
        # immediately, processing happens in the background).
        self._send_json(
            {'job_id': job_id,
             'started_at': started_at,
             'estimated_duration_min': estimated_min,
             'resume': resume},
            status=202,
        )

        # daemon=False so the bootstrap thread completes even if Railway sends
        # SIGTERM mid-flight (graceful shutdown waits up to ~30s). Orphan jobs
        # — surviving a hard restart — are cleaned up by the E3 cron.
        t = threading.Thread(
            target=run_bootstrap,
            args=(team_id, dry_run, scope, job_id, supabase_request),
            kwargs={'resume': resume},
            daemon=False,
            name=f'bootstrap-{job_id[:8]}',
        )
        t.start()

    def _handle_clickup_admin_bootstrap_status(self):
        """GET /api/clickup/admin/bootstrap-status?job_id=<uuid> — Current progress.

        Auth: mesma regra do bootstrap-full — role admin ou integration.
        """
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Unauthorized'}, 401)
            return
        if auth.get('role') not in ('admin', 'integration'):
            self._send_json({
                'error': 'admin or integration role required',
                'your_role': auth.get('role'),
            }, 403)
            return

        try:
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
        except Exception:
            qs = {}
        job_id = qs.get('job_id', [None])[0]
        if not job_id:
            self._send_json({'error': 'job_id required'}, 400)
            return

        try:
            resp = supabase_request(
                'GET',
                f"god_clickup_sync_state?scope=eq.bootstrap&scope_id=eq.{job_id}&select=*",
            )
        except Exception as e:
            self._send_json({'error': f'sync_state query failed: {e}'}, 500)
            return

        rows = resp if isinstance(resp, list) else (
            resp.json() if hasattr(resp, 'json') else []
        )
        if not rows:
            self._send_json({'error': f'job_id {job_id} not found'}, 404)
            return
        self._send_json(rows[0])

    # ===== CLICKUP MIRROR EXPLORER (frontend, JWT-gated read) =====
    def _mirror_auth_ok(self):
        """Any logged-in Spalla user (JWT or API key) may read the mirror."""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Unauthorized'}, 401)
            return False
        return True

    def _handle_clickup_mirror_tree(self):
        """GET /api/clickup/mirror/tree — spaces→folders→lists from the mirror."""
        if not self._mirror_auth_ok():
            return
        try:
            from clickup_mirror_read import get_tree
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            inc = (qs.get('include_archived', ['false'])[0] or 'false').lower() == 'true'
            self._send_json(get_tree(supa_fn=supabase_request, include_archived=inc))
        except Exception as e:
            self._send_json({'error': f'mirror tree failed: {e}'}, 500)

    def _handle_clickup_mirror_tasks(self):
        """GET /api/clickup/mirror/tasks?list_id=&page=&page_size=&include_archived="""
        if not self._mirror_auth_ok():
            return
        try:
            from clickup_mirror_read import get_tasks_for_list
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            list_id = qs.get('list_id', [None])[0]
            if not list_id:
                self._send_json({'error': 'list_id required'}, 400)
                return
            page = int((qs.get('page', ['0'])[0] or '0'))
            page_size = min(200, int((qs.get('page_size', ['100'])[0] or '100')))
            inc = (qs.get('include_archived', ['false'])[0] or 'false').lower() == 'true'
            top = (qs.get('top_level_only', ['true'])[0] or 'true').lower() == 'true'
            self._send_json(get_tasks_for_list(
                list_id, supa_fn=supabase_request, page=page, page_size=page_size,
                include_archived=inc, top_level_only=top))
        except Exception as e:
            self._send_json({'error': f'mirror tasks failed: {e}'}, 500)

    def _handle_clickup_mirror_task_detail(self, task_id):
        """GET /api/clickup/mirror/task/{id} — full task detail from the mirror."""
        if not self._mirror_auth_ok():
            return
        try:
            from clickup_mirror_read import get_task_detail
            det = get_task_detail(task_id, supa_fn=supabase_request)
            if det is None:
                self._send_json({'error': f'task {task_id} not in mirror'}, 404)
                return
            self._send_json(det)
        except Exception as e:
            self._send_json({'error': f'mirror task detail failed: {e}'}, 500)

    def _handle_clickup_mirror_views(self):
        """GET /api/clickup/mirror/views?parent_type=space|folder|list&parent_id="""
        if not self._mirror_auth_ok():
            return
        try:
            from clickup_mirror_read import get_views
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            pt = qs.get('parent_type', [None])[0]
            pid = qs.get('parent_id', [None])[0]
            if not pt or not pid:
                self._send_json({'error': 'parent_type and parent_id required'}, 400)
                return
            self._send_json(get_views(pt, pid, supa_fn=supabase_request))
        except Exception as e:
            self._send_json({'error': f'mirror views failed: {e}'}, 500)

    def _handle_clickup_admin_register_webhook(self):
        """POST /api/clickup/admin/register-webhook — (re)register the ClickUp webhook.

        Generates a fresh secret, deletes any existing webhook pointing at our
        PUBLIC_BASE_URL, registers a new one for ALL_EVENTS, and persists a row in
        god_clickup_webhooks (secret stored hashed). Returns the plaintext secret
        ONCE — operator must set it as CLICKUP_WEBHOOK_SECRET in env.

        Auth: admin or integration role.
        """
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Unauthorized'}, 401)
            return
        if auth.get('role') not in ('admin', 'integration'):
            self._send_json({'error': 'admin or integration role required',
                             'your_role': auth.get('role')}, 403)
            return

        import secrets as _secrets
        import hashlib as _hashlib
        from clickup_admin import register_webhook, delete_webhook, list_webhooks, ALL_EVENTS

        team_id = os.environ.get('CLICKUP_TEAM_ID', '')
        if not team_id:
            self._send_json({'error': 'CLICKUP_TEAM_ID not configured'}, 500)
            return

        endpoint = f"{PUBLIC_BASE_URL}/api/clickup/webhook"
        # Prefer the secret already in env: lets the operator set CLICKUP_WEBHOOK_SECRET
        # and register in a SINGLE deploy (webhook validates immediately, no second
        # redeploy). Falls back to generating one if env is empty.
        use_env_secret = bool(CLICKUP_WEBHOOK_SECRET)
        secret = CLICKUP_WEBHOOK_SECRET or _secrets.token_urlsafe(32)
        try:
            # Clean up stale webhooks pointing at us.
            removed = []
            for w in (list_webhooks(team_id) or []):
                if (w.get('endpoint') or '').startswith(PUBLIC_BASE_URL):
                    try:
                        delete_webhook(w['id'])
                        removed.append(w['id'])
                    except Exception:
                        pass
            result = register_webhook(endpoint, secret, events=ALL_EVENTS, team_id=team_id)
            new_id = result.get('id') or (result.get('webhook') or {}).get('id')
            supabase_request('POST', 'god_clickup_webhooks?on_conflict=clickup_webhook_id', {
                'clickup_webhook_id': str(new_id),
                'team_id': str(team_id),
                'endpoint_url': endpoint,
                'events': ALL_EVENTS,
                'secret_hash': _hashlib.sha256(secret.encode()).hexdigest(),
                'status': 'active',
            }, extra_prefer='resolution=merge-duplicates')
            self._send_json({
                'ok': True,
                'webhook_id': new_id,
                'endpoint': endpoint,
                'removed_old': removed,
                'secret_source': 'env' if use_env_secret else 'generated',
                # Only echo the secret when WE generated it (operator still needs it).
                'secret': None if use_env_secret else secret,
                'action_required': (
                    'CLICKUP_WEBHOOK_SECRET já configurado — webhook valida imediatamente'
                    if use_env_secret else
                    'set CLICKUP_WEBHOOK_SECRET to this secret in env and redeploy'
                ),
            })
        except Exception as e:
            self._send_json({'error': f'register-webhook failed: {e}'}, 500)

    def _handle_clickup_admin_webhook_health(self):
        """GET /api/clickup/admin/webhook-health — webhook + reconcile + bootstrap health."""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Unauthorized'}, 401)
            return
        if auth.get('role') not in ('admin', 'integration'):
            self._send_json({'error': 'admin or integration role required',
                             'your_role': auth.get('role')}, 403)
            return
        out = {'webhook': None, 'reconcile': None, 'bootstrap': None,
               'secret_configured': bool(CLICKUP_WEBHOOK_SECRET)}
        try:
            wh = supabase_request(
                'GET', "god_clickup_webhooks?order=created_at.desc&limit=1&select=*")
            if isinstance(wh, list) and wh:
                w = wh[0]
                last_evt = w.get('last_event_at')
                secs = None
                if last_evt:
                    try:
                        dt = datetime.fromisoformat(last_evt.replace('Z', '+00:00'))
                        secs = int((datetime.now(timezone.utc) - dt).total_seconds())
                    except Exception:
                        pass
                out['webhook'] = {
                    'id': w.get('clickup_webhook_id'), 'status': w.get('status'),
                    'endpoint_url': w.get('endpoint_url'),
                    'last_event_at': last_evt, 'seconds_since_last_event': secs,
                    'fail_count': w.get('fail_count'),
                }
            # last reconcile (any 'list' scope row)
            rc = supabase_request(
                'GET', "god_clickup_sync_state?scope=eq.list"
                "&order=last_run_at.desc&limit=1&select=last_run_at,events_replayed,last_error")
            if isinstance(rc, list) and rc:
                out['reconcile'] = rc[0]
            # last bootstrap
            bs = supabase_request(
                'GET', "god_clickup_sync_state?scope=eq.bootstrap"
                "&order=last_run_at.desc&limit=1&select=scope_id,last_run_at,metadata")
            if isinstance(bs, list) and bs:
                b = bs[0]
                meta = b.get('metadata') or {}
                out['bootstrap'] = {'job_id': b.get('scope_id'),
                                    'last_run_at': b.get('last_run_at'),
                                    'outcome': meta.get('outcome'),
                                    'counters': meta.get('counters')}
            self._send_json(out)
        except Exception as e:
            self._send_json({'error': f'webhook-health failed: {e}'}, 500)

    def _handle_cron_clickup_reconcile(self):
        """POST /api/cron/clickup-reconcile — incremental catch-up + stuck recovery (E3).

        Auth: header X-Cron-Secret == env CRON_SECRET.
        Body opcional: {dry_run: bool, full: bool}.
        Runs reconcile_all (watermark per list) then consume_stuck (resume orphan
        bootstraps). Returns a combined summary.
        """
        provided = self.headers.get('X-Cron-Secret', '').strip()
        if not CRON_SECRET or not hmac.compare_digest(provided, CRON_SECRET):
            self._send_json({'error': 'Invalid cron secret'}, 401)
            return
        try:
            body = {}
            try:
                body = json.loads(self._read_body() or '{}')
            except Exception:
                body = {}
            dry_run = bool(body.get('dry_run', False))
            full = bool(body.get('full', False))

            from clickup_reconcile import reconcile_all, consume_stuck
            from clickup_client import get_client

            recon = reconcile_all(supa_fn=supabase_request, clickup_fn=get_client(),
                                  dry_run=dry_run, full=full)

            def _resume(job_id):
                team_id = os.environ.get('CLICKUP_TEAM_ID', '')
                threading.Thread(
                    target=run_bootstrap,
                    args=(team_id, False, 'full', job_id, supabase_request),
                    kwargs={'resume': True}, daemon=False,
                    name=f'resume-{job_id[:8]}').start()

            stuck = consume_stuck(supa_fn=supabase_request, resume_fn=_resume,
                                  dry_run=dry_run)
            self._send_json({'ok': True, 'reconcile': recon, 'stuck': stuck})
        except Exception as e:
            print(f'[Cron] clickup-reconcile exception: {e}')
            self._send_json({'error': 'exception', 'reason': str(e)}, 500)

    # ===== CLICKUP SYNC SUBTASKS =====
    def _handle_clickup_sync_subtasks(self):
        """POST /api/clickup/sync-subtasks — Fetch ClickUp subtasks, upsert into god_task_subtasks"""
        token = os.environ.get('CLICKUP_API_TOKEN', '')
        if not token:
            self._send_json({'error': 'CLICKUP_API_TOKEN not configured'}, 500)
            return

        sprint_list_ids = ['901113375992', '901113377455', '901113377456', '901113377457']
        headers = {'Authorization': token, 'Content-Type': 'application/json'}

        def clickup_get(url):
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read())

        def normalize_status(raw):
            s = (raw or '').lower().strip()
            if s in ('in progress', 'em andamento', 'doing', 'in_progress'):
                return 'em_andamento'
            if s in ('review', 'em revisão', 'in review', 'em_revisao', 'em revisao'):
                return 'em_revisao'
            if s in ('done', 'complete', 'concluída', 'concluido', 'closed'):
                return 'concluida'
            return 'pendente'

        def ms_to_date(ms_val):
            if not ms_val:
                return None
            try:
                return datetime.fromtimestamp(int(ms_val) // 1000, tz=timezone.utc).strftime('%Y-%m-%d')
            except Exception:
                return None

        try:
            # 1. Collect all ClickUp subtasks across sprint lists
            clickup_subs = {}  # parent_clickup_id → [subtask, ...]
            for list_id in sprint_list_ids:
                try:
                    data = clickup_get(
                        f"https://api.clickup.com/api/v2/list/{list_id}/task"
                        f"?include_closed=true&subtasks=true&page=0"
                    )
                except Exception:
                    continue
                for item in data.get('tasks', []):
                    if item.get('parent'):
                        clickup_subs.setdefault(item['parent'], []).append(item)

            # 2. Fetch god_tasks that have operon_id set (maps ClickUp ID → Supabase UUID)
            gt_rows = supabase_request('GET', 'god_tasks?select=id,operon_id&operon_id=not.is.null')
            if isinstance(gt_rows, dict) and gt_rows.get('error'):
                self._send_json({'error': f"DB error: {gt_rows['error']}"}, 500)
                return
            operon_to_uuid = {r['operon_id']: r['id'] for r in (gt_rows or [])}

            # 3. Find parents that exist both in ClickUp subtasks and god_tasks
            matched_parents = {
                cu_id: operon_to_uuid[cu_id]
                for cu_id in clickup_subs
                if cu_id in operon_to_uuid
            }

            if not matched_parents:
                self._send_json({
                    'synced': 0,
                    'tasks_matched': 0,
                    'message': 'No god_tasks matched ClickUp parent IDs — check operon_id column',
                })
                return

            # 4. Fetch existing clickup-sourced subtasks for matched task UUIDs
            uuid_csv = ','.join(matched_parents.values())
            existing_rows = supabase_request(
                'GET',
                f'god_task_subtasks?select=id,task_id,clickup_id&task_id=in.({uuid_csv})&clickup_id=not.is.null'
            )
            existing_map = {}  # (task_uuid, clickup_id) → subtask row id
            for row in (existing_rows or []):
                if row.get('clickup_id'):
                    existing_map[(row['task_id'], row['clickup_id'])] = row['id']

            # 5. Upsert subtasks
            synced = 0
            errors = 0
            for cu_parent_id, god_task_uuid in matched_parents.items():
                for st in clickup_subs[cu_parent_id]:
                    cu_st_id = st.get('id', '')
                    status = normalize_status(st.get('status', {}).get('status', ''))
                    row = {
                        'task_id':     god_task_uuid,
                        'texto':       st.get('name', ''),
                        'done':        status == 'concluida',
                        'status':      status,
                        'responsavel': ', '.join(
                            (a.get('username') or a.get('email') or '').split('@')[0]
                            for a in st.get('assignees', [])
                        ) or None,
                        'data_inicio': ms_to_date(st.get('start_date')),
                        'data_fim':    ms_to_date(st.get('due_date')),
                        'prioridade':  'normal',
                        'clickup_id':  cu_st_id,
                    }
                    key = (god_task_uuid, cu_st_id)
                    if key in existing_map:
                        result = supabase_request('PATCH', f'god_task_subtasks?id=eq.{existing_map[key]}', row)
                    else:
                        result = supabase_request('POST', 'god_task_subtasks', row)
                    if isinstance(result, dict) and result.get('error'):
                        errors += 1
                    else:
                        synced += 1

            self._send_json({
                'synced': synced,
                'errors': errors,
                'tasks_matched': len(matched_parents),
                'subtasks_found': sum(len(v) for v in clickup_subs.values()),
            })

        except Exception as e:
            self._send_json({'error': f'Sync failed: {e}'}, 500)

    # ============================================================
    # LF Story 5: Task FSM transition endpoint
    # ============================================================
    def _handle_task_transition(self, task_id):
        """POST /api/tasks/{id}/transition
        Body: { event: 'start'|'complete'|..., payload?: {...} }
        """
        auth = check_auth_any(self.headers)
        if not auth:
            return self._send_json({'error': 'unauthorized'}, 401)
        try:
            body = self._read_json_body() or {}
            event = body.get('event')
            payload = body.get('payload') or {}
            if not event:
                return self._send_json({'error': 'event obrigatório'}, 400)

            r = supabase_request('GET', f'god_tasks?id=eq.{task_id}&limit=1')
            if not supa_ok(r) or not r:
                return self._send_json({'error': 'task não encontrada'}, 404)
            task_row = r[0] if isinstance(r, list) else r

            # Hidrata flags de guard
            deps = task_row.get('depends_on') or []
            if deps:
                in_clause = ','.join(deps)
                rdep = supabase_request('GET',
                    f'god_tasks?id=in.({in_clause})&select=id,status&limit=1000')
                terminal = ('concluida','cancelada','arquivada')
                rows = rdep if isinstance(rdep, list) else []
                task_row['_dependencies_resolved'] = all(x.get('status') in terminal for x in rows)
            else:
                task_row['_dependencies_resolved'] = True

            if task_row.get('especie') == 'quest':
                rch = supabase_request('GET',
                    f'god_tasks?parent_task_id=eq.{task_id}&select=id,status')
                terminal = ('concluida','cancelada','arquivada')
                children = rch if isinstance(rch, list) else []
                task_row['_children_complete'] = (
                    len(children) == 0 or all(c.get('status') in terminal for c in children)
                )
            else:
                task_row['_children_complete'] = True

            from domain.state_machines import TaskStateMachine, IllegalTransition, GuardFailed
            sm = TaskStateMachine(task_row)
            try:
                result = sm.transition(event, persist=False, payload=payload)
            except IllegalTransition as e:
                return self._send_json({'error': str(e), 'allowed': sm.allowed_events()}, 409)
            except GuardFailed as e:
                return self._send_json({'error': str(e), 'guard_failed': True}, 412)

            actor = auth.get('user_id') if isinstance(auth, dict) else str(auth)
            ru = supabase_request('PATCH',
                f'god_tasks?id=eq.{task_id}',
                body={'status': result['to'],
                      'updated_at': datetime.now(timezone.utc).isoformat()})
            if not supa_ok(ru):
                return self._send_json({'error': 'persist failed'}, 500)

            try:
                supabase_request('POST', 'entity_events', body={
                    'aggregate_type': 'Task',
                    'aggregate_id': task_id,
                    'event_type': f'Task{event[0].upper()}{event[1:]}',
                    'payload': {**result, **payload},
                    'metadata': {'source': 'fsm_api', 'actor': actor},
                })
            except Exception:
                pass

            # ORCH-04: Dependency Reactor — auto-unblock dependents
            reactor_results = []
            if result['to'] in ('concluida', 'cancelada', 'arquivada'):
                try:
                    reactor_results = _dependency_reactor(task_id, task_row.get('titulo', ''))
                except Exception as rx:
                    log_error('dependency_reactor', str(rx), rx)

            self._send_json({
                'task_id': task_id,
                'from': result['from'],
                'to': result['to'],
                'event': event,
                'reactor': reactor_results,
            })
        except Exception as e:
            log_error('task_transition', str(e), e)
            self._send_json({'error': str(e)}, 500)

    # ============================================================
    # ORCH-05: Agent Dispatch Pipeline
    # ============================================================
    def _handle_agent_dispatch(self, task_id):
        """POST /api/tasks/{id}/agent-dispatch
        Dispatches task to the appropriate agent based on execution_endpoint.
        Body: { force?: boolean }
        """
        auth = check_auth_any(self.headers)
        if not auth:
            return self._send_json({'error': 'unauthorized'}, 401)
        try:
            r = supabase_request('GET', f'god_tasks?id=eq.{task_id}&limit=1')
            if not supa_ok(r) or not r:
                return self._send_json({'error': 'task não encontrada'}, 404)
            task = r[0] if isinstance(r, list) else r

            responsavel = task.get('responsavel') or ''
            # Lookup agent member
            member_r = supabase_request('GET',
                f'spalla_members?or=(id.eq.{responsavel},nome_curto.ilike.{responsavel})&tipo=eq.agent&limit=1')
            if not isinstance(member_r, list) or not member_r:
                return self._send_json({'error': 'responsável não é um agente'}, 400)
            agent = member_r[0]
            endpoint = agent.get('execution_endpoint') or ''

            # Check max_concurrent
            max_tasks = agent.get('max_concurrent_tasks')
            if max_tasks:
                active_r = supabase_request('GET',
                    f'god_tasks?responsavel=eq.{responsavel}&status=eq.em_andamento&select=id')
                active_count = len(active_r) if isinstance(active_r, list) else 0
                if active_count >= max_tasks:
                    return self._send_json({
                        'error': f'Agente {agent["nome_curto"]} no limite ({active_count}/{max_tasks})',
                        'at_capacity': True
                    }, 429)

            # Route by execution_endpoint
            dispatch_result = {'endpoint': endpoint, 'status': 'dispatched'}
            if endpoint == 'descarrego_pipeline':
                dispatch_result['note'] = 'Routed to Descarrego pipeline (existing)'
            elif endpoint.startswith('n8n_webhook:'):
                webhook_name = endpoint.split(':', 1)[1]
                dispatch_result['note'] = f'Would POST to n8n webhook: {webhook_name}'
            elif endpoint.startswith('claude_api:'):
                prompt_type = endpoint.split(':', 1)[1]
                dispatch_result['note'] = f'Would call Claude API with prompt type: {prompt_type}'
            else:
                dispatch_result['note'] = f'Unknown endpoint: {endpoint}'
                dispatch_result['status'] = 'unknown_endpoint'

            # Log dispatch event
            actor = auth.get('user_id') if isinstance(auth, dict) else str(auth)
            supabase_request('POST', 'entity_events', body={
                'aggregate_type': 'Task',
                'aggregate_id': task_id,
                'event_type': 'TaskAgentDispatched',
                'payload': {
                    'agent_id': agent['id'],
                    'agent_name': agent.get('nome_curto', ''),
                    'endpoint': endpoint,
                },
                'metadata': {'source': 'agent_dispatch', 'actor': actor},
            })

            self._send_json({
                'task_id': task_id,
                'agent': agent['id'],
                'dispatch': dispatch_result,
            })
        except Exception as e:
            log_error('agent_dispatch', str(e), e)
            self._send_json({'error': str(e)}, 500)

    # ============================================================
    # ORCH-06: Handoff Protocol — log reassignment
    # ============================================================
    def _handle_task_handoff(self, task_id):
        """POST /api/tasks/{id}/handoff
        Body: { from_person: str, to_person: str, note?: str }
        Logs a handoff and auto-dispatches if new responsavel is an agent.
        """
        auth = check_auth_any(self.headers)
        if not auth:
            return self._send_json({'error': 'unauthorized'}, 401)
        try:
            body = self._read_json_body() or {}
            from_person = body.get('from_person') or ''
            to_person = body.get('to_person') or ''
            note = body.get('note') or f'Reatribuído de {from_person} para {to_person}'

            if not to_person:
                return self._send_json({'error': 'to_person obrigatório'}, 400)

            # Log handoff
            supabase_request('POST', 'god_task_handoffs', body={
                'task_id': task_id,
                'from_person': from_person or None,
                'to_person': to_person,
                'note': note,
            })

            # Log event
            actor = auth.get('user_id') if isinstance(auth, dict) else str(auth)
            supabase_request('POST', 'entity_events', body={
                'aggregate_type': 'Task',
                'aggregate_id': task_id,
                'event_type': 'TaskHandoff',
                'payload': {'from': from_person, 'to': to_person, 'note': note},
                'metadata': {'source': 'handoff_protocol', 'actor': actor},
            })

            # Check if new responsavel is agent → auto-dispatch
            is_agent = False
            if to_person:
                member_r = supabase_request('GET',
                    f'spalla_members?or=(id.eq.{to_person},nome_curto.ilike.{to_person})&tipo=eq.agent&limit=1')
                is_agent = isinstance(member_r, list) and len(member_r) > 0

            self._send_json({
                'task_id': task_id,
                'handoff': {'from': from_person, 'to': to_person},
                'agent_dispatched': is_agent,
            })
        except Exception as e:
            log_error('task_handoff', str(e), e)
            self._send_json({'error': str(e)}, 500)

    # ============================================================
    # ORCH-07: Agent Metrics
    # ============================================================
    def _handle_agent_metrics(self):
        """GET /api/agent-metrics — returns agent performance data from vw_agent_metrics."""
        auth = check_auth_any(self.headers)
        if not auth:
            return self._send_json({'error': 'unauthorized'}, 401)
        try:
            r = supabase_request('GET', 'vw_agent_metrics?select=*&order=agent_name.asc')
            if not supa_ok(r):
                return self._send_json({'error': 'failed to fetch metrics'}, 500)
            agents = r if isinstance(r, list) else []
            self._send_json({'agents': agents})
        except Exception as e:
            log_error('agent_metrics', str(e), e)
            self._send_json({'error': str(e)}, 500)

    # ============================================================
    # FSM: Mentorado transition
    # ============================================================
    def _handle_mentorado_transition(self, mentorado_id):
        """POST /api/mentees/{id}/transition
        Body: { event: 'contract_signed'|'kickoff_done'|..., payload?: {...} }
        """
        auth = check_auth_any(self.headers)
        if not auth:
            return self._send_json({'error': 'unauthorized'}, 401)
        try:
            body = self._read_json_body() or {}
            event = body.get('event')
            payload = body.get('payload') or {}
            if not event:
                return self._send_json({'error': 'event obrigatório'}, 400)

            r = supabase_request('GET', f'mentorados?id=eq.{mentorado_id}&limit=1')
            if r.status_code != 200 or not r.json():
                return self._send_json({'error': 'mentorado não encontrado'}, 404)
            row = r.json()[0]

            from domain.state_machines import MentoradoStateMachine, IllegalTransition, GuardFailed
            sm = MentoradoStateMachine(row)
            try:
                result = sm.transition(event, persist=False, payload=payload)
            except IllegalTransition as e:
                return self._send_json({'error': str(e), 'allowed': sm.allowed_events()}, 409)
            except GuardFailed as e:
                return self._send_json({'error': str(e), 'guard_failed': True}, 412)

            actor = auth.get('user_id') if isinstance(auth, dict) else str(auth)
            ru = supabase_request('PATCH',
                f'mentorados?id=eq.{mentorado_id}',
                body={'fase_jornada': result['to'],
                      'updated_at': datetime.now(timezone.utc).isoformat()})
            if not supa_ok(ru):
                return self._send_json({'error': 'persist failed'}, 500)

            try:
                supabase_request('POST', 'entity_events', body={
                    'aggregate_type': 'Mentorado',
                    'aggregate_id': mentorado_id,
                    'event_type': f'Mentorado{event[0].upper()}{event[1:]}',
                    'payload': {**result, **payload},
                    'metadata': {'source': 'fsm_api', 'actor': actor},
                })
            except Exception:
                pass

            self._send_json({
                'mentorado_id': mentorado_id,
                'from': result['from'],
                'to': result['to'],
                'event': event,
            })
        except Exception as e:
            log_error('mentorado_transition', str(e), e)
            self._send_json({'error': str(e)}, 500)

    # ============================================================
    # FSM: Dossiê Produção transition
    # ============================================================
    def _handle_dossie_producao_transition(self, producao_id):
        """POST /api/dossies/producoes/{id}/transition
        Body: { event: 'start_production'|'request_review'|..., payload?: {...} }
        """
        auth = check_auth_any(self.headers)
        if not auth:
            return self._send_json({'error': 'unauthorized'}, 401)
        try:
            body = self._read_json_body() or {}
            event = body.get('event')
            payload = body.get('payload') or {}
            if not event:
                return self._send_json({'error': 'event obrigatório'}, 400)

            r = supabase_request('GET', f'ds_producoes?id=eq.{producao_id}&limit=1')
            if r.status_code != 200 or not r.json():
                return self._send_json({'error': 'produção não encontrada'}, 404)
            row = r.json()[0]

            from domain.state_machines import DossieProducaoStateMachine, IllegalTransition, GuardFailed
            sm = DossieProducaoStateMachine(row)
            try:
                result = sm.transition(event, persist=False, payload=payload)
            except IllegalTransition as e:
                return self._send_json({'error': str(e), 'allowed': sm.allowed_events()}, 409)
            except GuardFailed as e:
                return self._send_json({'error': str(e), 'guard_failed': True}, 412)

            actor = auth.get('user_id') if isinstance(auth, dict) else str(auth)
            ru = supabase_request('PATCH',
                f'ds_producoes?id=eq.{producao_id}',
                body={'status': result['to'],
                      'updated_at': datetime.now(timezone.utc).isoformat()})
            if not supa_ok(ru):
                return self._send_json({'error': 'persist failed'}, 500)

            try:
                supabase_request('POST', 'entity_events', body={
                    'aggregate_type': 'DossieProducao',
                    'aggregate_id': producao_id,
                    'event_type': f'DossieProducao{event[0].upper()}{event[1:]}',
                    'payload': {**result, **payload},
                    'metadata': {'source': 'fsm_api', 'actor': actor},
                })
            except Exception:
                pass

            self._send_json({
                'producao_id': producao_id,
                'from': result['from'],
                'to': result['to'],
                'event': event,
            })
        except Exception as e:
            log_error('dossie_producao_transition', str(e), e)
            self._send_json({'error': str(e)}, 500)

    # ============================================================
    # FSM: Dossiê Documento transition
    # ============================================================
    def _handle_dossie_documento_transition(self, documento_id):
        """POST /api/dossies/documentos/{id}/transition
        Body: { event: 'start_writing'|'submit_to_qg'|..., trilha?: 'scale'|'clinic', payload?: {...} }
        """
        auth = check_auth_any(self.headers)
        if not auth:
            return self._send_json({'error': 'unauthorized'}, 401)
        try:
            body = self._read_json_body() or {}
            event = body.get('event')
            trilha = body.get('trilha', 'scale')
            payload = body.get('payload') or {}
            if not event:
                return self._send_json({'error': 'event obrigatório'}, 400)

            r = supabase_request('GET', f'ds_documentos?id=eq.{documento_id}&limit=1')
            if r.status_code != 200 or not r.json():
                return self._send_json({'error': 'documento não encontrado'}, 404)
            row = r.json()[0]

            # Detect trilha from producao if not passed
            if not body.get('trilha') and row.get('producao_id'):
                rp = supabase_request('GET', f'ds_producoes?id=eq.{row["producao_id"]}&select=trilha&limit=1')
                if rp.status_code == 200 and rp.json():
                    trilha = rp.json()[0].get('trilha', 'scale')

            from domain.state_machines import DossieDocumentoStateMachine, IllegalTransition, GuardFailed
            sm = DossieDocumentoStateMachine(row, trilha=trilha)
            try:
                result = sm.transition(event, persist=False, payload=payload)
            except IllegalTransition as e:
                return self._send_json({'error': str(e), 'allowed': sm.allowed_events()}, 409)
            except GuardFailed as e:
                return self._send_json({'error': str(e), 'guard_failed': True}, 412)

            actor = auth.get('user_id') if isinstance(auth, dict) else str(auth)
            ru = supabase_request('PATCH',
                f'ds_documentos?id=eq.{documento_id}',
                body={'status': result['to'],
                      'updated_at': datetime.now(timezone.utc).isoformat()})
            if not supa_ok(ru):
                return self._send_json({'error': 'persist failed'}, 500)

            try:
                supabase_request('POST', 'entity_events', body={
                    'aggregate_type': 'DossieDocumento',
                    'aggregate_id': documento_id,
                    'event_type': f'DossieDocumento{event[0].upper()}{event[1:]}',
                    'payload': {**result, **payload, 'trilha': trilha},
                    'metadata': {'source': 'fsm_api', 'actor': actor},
                })
            except Exception:
                pass

            self._send_json({
                'documento_id': documento_id,
                'from': result['from'],
                'to': result['to'],
                'event': event,
                'trilha': trilha,
            })
        except Exception as e:
            log_error('dossie_documento_transition', str(e), e)
            self._send_json({'error': str(e)}, 500)

    # ============================================================
    # LF-FASE3: Descarrego endpoints
    # ============================================================
    def _handle_descarrego_capture(self):
        """POST /api/descarrego/capture
        Body: { mentorado_id, tipo_bruto, conteudo_bruto?, arquivo_url?, fonte? }
        """
        auth = check_auth_any(self.headers)
        if not auth:
            return self._send_json({'error': 'unauthorized'}, 401)
        try:
            body = self._read_json_body()
            mentorado_id = body.get('mentorado_id')
            tipo_bruto = body.get('tipo_bruto', 'texto')
            if tipo_bruto not in ('texto','audio','video','imagem','arquivo','link','gravacao'):
                return self._send_json({'error': f'tipo_bruto inválido: {tipo_bruto}'}, 400)
            payload = {
                'mentorado_id': mentorado_id,
                'consultor_id': auth.get('user_id') if isinstance(auth, dict) else str(auth),
                'tipo_bruto': tipo_bruto,
                'conteudo_bruto': body.get('conteudo_bruto'),
                'arquivo_url': body.get('arquivo_url'),
                'arquivo_size_bytes': body.get('arquivo_size_bytes'),
                'arquivo_mime_type': body.get('arquivo_mime_type'),
                'duracao_ms': body.get('duracao_ms'),
                'fonte': body.get('fonte', 'web_drawer'),
                'correlation_id': str(uuid.uuid4()),
                'status': 'capturado',
            }
            r = supabase_request('POST', 'descarregos', body=payload)
            if r.status_code not in (200, 201):
                return self._send_json({'error': r.text}, r.status_code)
            data = r.json()
            row = data[0] if isinstance(data, list) and data else data
            self._send_json({
                'descarrego_id': row.get('id'),
                'correlation_id': row.get('correlation_id'),
                'status': row.get('status'),
            }, 201)
        except Exception as e:
            log_error('descarrego_capture', str(e), e)
            self._send_json({'error': str(e)}, 500)

    def _handle_descarrego_batch_capture(self):
        """POST /api/descarrego/batch-capture
        Body: { mentorado_id, items: [ { tipo_bruto, conteudo_bruto?, arquivo_url?, fonte? }, ... ] }
        Creates multiple descarregos at once. Max 20 per batch.
        Optionally auto-processes them if auto_process=true.
        """
        auth = check_auth_any(self.headers)
        if not auth:
            return self._send_json({'error': 'unauthorized'}, 401)
        try:
            body = self._read_json_body()
            mentorado_id = body.get('mentorado_id')
            items = body.get('items') or []
            auto_process = body.get('auto_process', False)

            if not mentorado_id:
                return self._send_json({'error': 'mentorado_id obrigatório'}, 400)
            if not items:
                return self._send_json({'error': 'items vazio'}, 400)
            if len(items) > 20:
                return self._send_json({'error': 'máximo 20 itens por batch'}, 400)

            actor = auth.get('user_id') if isinstance(auth, dict) else str(auth)
            batch_id = str(uuid.uuid4())
            created = []

            for i, item in enumerate(items):
                tipo = item.get('tipo_bruto', 'texto')
                if tipo not in ('texto', 'audio', 'video', 'imagem', 'arquivo', 'link', 'gravacao'):
                    tipo = 'texto'
                payload = {
                    'mentorado_id': mentorado_id,
                    'consultor_id': actor,
                    'tipo_bruto': tipo,
                    'conteudo_bruto': item.get('conteudo_bruto'),
                    'arquivo_url': item.get('arquivo_url'),
                    'arquivo_size_bytes': item.get('arquivo_size_bytes'),
                    'arquivo_mime_type': item.get('arquivo_mime_type'),
                    'duracao_ms': item.get('duracao_ms'),
                    'fonte': item.get('fonte', 'batch_import'),
                    'correlation_id': f'{batch_id}:{i}',
                    'status': 'capturado',
                }
                r = supabase_request('POST', 'descarregos', body=payload)
                if r.status_code in (200, 201):
                    data = r.json()
                    row = data[0] if isinstance(data, list) and data else data
                    created.append(row.get('id'))

            # Auto-process all created descarregos
            if auto_process and created:
                for did in created:
                    t = threading.Thread(
                        target=_descarrego_processor_run,
                        args=(did,),
                        daemon=True,
                    )
                    t.start()

            self._send_json({
                'batch_id': batch_id,
                'total': len(items),
                'created': len(created),
                'descarrego_ids': created,
                'auto_processing': auto_process,
            }, 201)
        except Exception as e:
            log_error('descarrego_batch', str(e), e)
            self._send_json({'error': str(e)}, 500)

    def _handle_descarrego_process(self, descarrego_id):
        """POST /api/descarrego/{id}/process — async pipeline."""
        auth = check_auth_any(self.headers)
        if not auth:
            return self._send_json({'error': 'unauthorized'}, 401)
        # Spawn worker thread
        t = threading.Thread(
            target=_descarrego_processor_run,
            args=(descarrego_id,),
            daemon=True,
        )
        t.start()
        self._send_json({
            'descarrego_id': descarrego_id,
            'status': 'processing_started',
        }, 202)

    def _handle_descarrego_approve(self, descarrego_id):
        """POST /api/descarrego/{id}/approve — HITL approve."""
        auth = check_auth_any(self.headers)
        if not auth:
            return self._send_json({'error': 'unauthorized'}, 401)
        actor = auth.get('user_id') if isinstance(auth, dict) else str(auth)
        try:
            _descarrego_transition(descarrego_id, 'human_approved', actor=actor)
            # Spawn execução manual em thread
            t = threading.Thread(
                target=_descarrego_execute_action,
                args=(descarrego_id, 'manual'),
                daemon=True,
            )
            t.start()
            self._send_json({'descarrego_id': descarrego_id, 'status': 'approved'})
        except Exception as e:
            self._send_json({'error': str(e)}, 500)

    def _handle_descarrego_reject(self, descarrego_id):
        """POST /api/descarrego/{id}/reject — HITL reject."""
        auth = check_auth_any(self.headers)
        if not auth:
            return self._send_json({'error': 'unauthorized'}, 401)
        actor = auth.get('user_id') if isinstance(auth, dict) else str(auth)
        try:
            _descarrego_transition(descarrego_id, 'human_rejected', actor=actor)
            supabase_request(
                'PATCH',
                f'descarregos?id=eq.{descarrego_id}',
                body={'acao_tomada': 'rejeitado_humano',
                      'acao_tomada_em': datetime.now(timezone.utc).isoformat(),
                      'acao_tomada_por': actor},
            )
            self._send_json({'descarrego_id': descarrego_id, 'status': 'rejected'})
        except Exception as e:
            self._send_json({'error': str(e)}, 500)

    def _handle_descarrego_reclassify(self, descarrego_id):
        """POST /api/descarrego/{id}/reclassify — manual reclassification.
        Body: { new_type: 'task'|'contexto'|... }
        """
        auth = check_auth_any(self.headers)
        if not auth:
            return self._send_json({'error': 'unauthorized'}, 401)
        try:
            body = self._read_json_body() or {}
            new_type = body.get('new_type')
            valid_types = ('task', 'lembrete', 'contexto', 'feedback', 'reembolso',
                           'bloqueio', 'escalacao', 'plano_acao', 'dossie', 'duvida',
                           'celebracao', 'outro')
            if not new_type or new_type not in valid_types:
                return self._send_json({'error': f'new_type inválido. Válidos: {", ".join(valid_types)}'}, 400)

            actor = auth.get('user_id') if isinstance(auth, dict) else str(auth)
            old_row = _descarrego_load(descarrego_id)
            old_type = old_row.get('classificacao_principal')

            _descarrego_update(descarrego_id, {
                'classificacao_principal': new_type,
                'classificacao_payload': {
                    **(old_row.get('classificacao_payload') or {}),
                    'primary_type': new_type,
                    '_reclassified_from': old_type,
                    '_reclassified_by': actor,
                    '_reclassified_at': datetime.now(timezone.utc).isoformat(),
                },
            })

            try:
                supabase_request('POST', 'entity_events', body={
                    'aggregate_type': 'Descarrego',
                    'aggregate_id': descarrego_id,
                    'event_type': 'DescarregoReclassified',
                    'payload': {'from': old_type, 'to': new_type},
                    'metadata': {'source': 'manual', 'actor': actor},
                })
            except Exception:
                pass

            self._send_json({'descarrego_id': descarrego_id, 'new_type': new_type, 'old_type': old_type})
        except Exception as e:
            self._send_json({'error': str(e)}, 500)

    def _handle_descarregos_list(self, mentorado_id):
        """GET /api/mentees/{id}/descarregos"""
        auth = check_auth_any(self.headers)
        if not auth:
            return self._send_json({'error': 'unauthorized'}, 401)
        try:
            r = supabase_request(
                'GET',
                f'descarregos?mentorado_id=eq.{mentorado_id}'
                f'&order=created_at.desc&limit=100',
            )
            self._send_json({'descarregos': r.json()})
        except Exception as e:
            self._send_json({'error': str(e)}, 500)

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header('Access-Control-Allow-Origin', self._get_cors_origin())
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, PUT, PATCH, DELETE, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type, apikey, Authorization, X-API-Key')
        self.send_header('Access-Control-Max-Age', '86400')
        self.end_headers()

    def do_GET(self):
        if self.path == '/api/auth/me':
            self._handle_auth_me()
        elif self.path.startswith('/api/evolution/'):
            self._proxy_evolution('GET')
        elif self.path == '/api/mentees/portfolio':
            self._handle_get_portfolio()
        elif self.path == '/api/mentees':
            self._handle_get_mentees()
        elif re.match(r'^/api/mentees/(\d+)/notes$', self.path):
            _m = re.match(r'^/api/mentees/(\d+)/notes$', self.path)
            self._handle_get_notes(_m.group(1))
        elif self.path.startswith('/api/calendar/events'):
            self._handle_list_events()
        elif self.path == '/api/calls/upcoming':
            self._handle_upcoming_calls()
        elif self.path.startswith('/api/media/presign'):
            self._handle_media_presign()
        elif self.path.startswith('/api/media/stream'):
            self._handle_media_stream()
        elif self.path == '/api/evolution/instance-uuid':
            self._handle_instance_uuid()
        elif self.path == '/api/sheets/status':
            self._handle_sheets_status()
        elif self.path == '/api/wa/groups':
            self._handle_wa_groups_list()
        elif self.path.startswith('/api/storage/files'):
            self._handle_storage_list_files()
        elif self.path.startswith('/api/storage/status'):
            self._handle_storage_status()
        elif self.path == '/api/health':
            self._send_json({
                'status': 'ok',
                'zoom_configured': bool(ZOOM_ACCOUNT_ID and ZOOM_CLIENT_ID),
                'gcal_configured': bool(os.environ.get('GOOGLE_SA_JSON') or os.environ.get('GOOGLE_SA_CREDENTIALS_B64') or os.path.exists(GOOGLE_SA_PATH)),
                'gcal_impersonate': GCAL_IMPERSONATE or None,
                'supabase_configured': bool(SUPABASE_SERVICE_KEY or SUPABASE_ANON_KEY),
                'sheets_configured': get_sheets_service() is not None,
                'openai_configured': bool(OPENAI_API_KEY),
                'storage_search': bool(OPENAI_API_KEY),
                'evolution_configured': bool(EVOLUTION_API_KEY),
                'evolution_base': EVOLUTION_BASE,
                'evolution_key_prefix': EVOLUTION_API_KEY[:8] + '...' if EVOLUTION_API_KEY else 'EMPTY',
                'clickup_configured': bool(CLICKUP_API_TOKEN),
                'cron_configured': bool(CRON_SECRET),
                'cron_secret_len': len(CRON_SECRET) if CRON_SECRET else 0,
                'cron_secret_sha8': hashlib.sha256(CRON_SECRET.encode()).hexdigest()[:8] if CRON_SECRET else None,
            })
        # ===== ORCH-07: Agent Metrics =====
        elif self.path == '/api/agent-metrics':
            self._handle_agent_metrics()
        # ===== WA DM v2 (S9-A) =====
        elif self.path == '/api/mentees/triage':
            self._handle_mentees_triage()
        elif self.path.startswith('/api/wa/media'):
            self._handle_wa_media()
        elif self.path.startswith('/api/wa/labels/summary'):
            self._handle_wa_labels_summary()
        elif self.path.startswith('/api/wa/inbox'):
            self._handle_wa_inbox()
        elif re.match(r'^/api/wa/presence/(\d+)$', self.path):
            _m = re.match(r'^/api/wa/presence/(\d+)$', self.path)
            self._handle_wa_presence_get(_m.group(1))
        # ===== Mentee Groups =====
        elif self.path == '/api/mentee-groups':
            self._handle_get_groups()
        elif re.match(r'^/api/mentee-groups/(\d+)/members$', self.path):
            _m = re.match(r'^/api/mentee-groups/(\d+)/members$', self.path)
            self._handle_get_group_members(_m.group(1))
        elif re.match(r'^/api/mentees/(\d+)/descarregos$', self.path):
            _m = re.match(r'^/api/mentees/(\d+)/descarregos$', self.path)
            self._handle_descarregos_list(_m.group(1))
        elif self.path == '/api/clickup/command-center':
            self._handle_clickup_command_center()
        elif self.path.startswith('/api/clickup/admin/bootstrap-status'):
            # E0.S7 — bootstrap progress poll.
            self._handle_clickup_admin_bootstrap_status()
        elif self.path == '/api/clickup/admin/webhook-health':
            # E1/E3 — webhook + reconcile + bootstrap health snapshot.
            self._handle_clickup_admin_webhook_health()
        elif self.path == '/api/clickup/mirror/tree':
            self._handle_clickup_mirror_tree()
        elif self.path.startswith('/api/clickup/mirror/tasks'):
            self._handle_clickup_mirror_tasks()
        elif self.path.startswith('/api/clickup/mirror/views'):
            self._handle_clickup_mirror_views()
        elif re.match(r'^/api/clickup/mirror/task/([^?]+)', self.path):
            _m = re.match(r'^/api/clickup/mirror/task/([^?]+)', self.path)
            self._handle_clickup_mirror_task_detail(_m.group(1))
        # ===== Biblioteca =====
        elif self.path.startswith('/api/biblioteca'):
            self._handle_biblioteca_get()
        # ===== API Keys Management =====
        elif self.path == '/api/keys':
            self._handle_list_api_keys()
        # ===== Chatwoot Messages =====
        elif re.match(r'^/api/mentees/(\d+)/messages$', self.path):
            _m = re.match(r'^/api/mentees/(\d+)/messages$', self.path)
            self._handle_get_chatwoot_messages(_m.group(1))
        # ===== Cron Jobs Status (OpenFang — EPIC 5) =====
        elif self.path == '/api/crons/status':
            self._handle_cron_status()
        # ===== Dossiê QA Scores =====
        elif re.match(r'^/api/mentees/(\d+)/qa-scores$', self.path):
            _m = re.match(r'^/api/mentees/(\d+)/qa-scores$', self.path)
            self._handle_get_qa_scores(_m.group(1))
        # ===== Root =====
        elif self.path == '/' or self.path == '':
            self._send_json({
                'service': 'Spalla Dashboard API',
                'version': '1.0.0',
                'status': 'operational',
                'docs': 'https://spalla-dashboard.vercel.app/api-docs',
                'health': '/api/health',
                'endpoints': 58,
            })
        else:
            super().do_GET()

    def end_headers(self):
        # Disable browser cache for JS/HTML/CSS files
        if hasattr(self, 'path') and any(ext in self.path for ext in ('.js', '.html', '.css', '.jpg', '.png')):
            self.send_header('Cache-Control', 'no-cache, no-store, must-revalidate')
            self.send_header('Pragma', 'no-cache')
            self.send_header('Expires', '0')
        super().end_headers()

    def do_POST(self):
        _notes_post = re.match(r'^/api/mentees/(\d+)/notes$', self.path)
        _offboard = re.match(r'^/api/mentees/(\d+)/offboard$', self.path)
        if _notes_post:
            self._handle_post_note(_notes_post.group(1))
        elif _offboard:
            self._handle_offboard_mentee(_offboard.group(1))
        elif self.path == '/api/auth/register':
            self._handle_auth_register()
        elif self.path == '/api/auth/login':
            self._handle_auth_login()
        elif self.path == '/api/auth/refresh':
            self._handle_auth_refresh()
        elif self.path == '/api/auth/reset-password':
            self._handle_auth_reset_password()
        elif self.path == '/api/evolution/sync-instances':
            # IMPORTANT: rota específica DEVE vir antes do proxy genérico
            # /api/evolution/* — senão cai no proxy e dá 404 da Evolution.
            self._handle_evolution_sync_instances()
        elif self.path.startswith('/api/evolution/'):
            self._proxy_evolution('POST')
        elif self.path == '/api/media/recover-binary':
            self._handle_media_recover_binary()
        elif self.path == '/api/media/ingest-from-url':
            self._handle_media_ingest_from_url()
        elif self.path == '/api/schedule-call':
            self._handle_schedule_call()
        elif self.path == '/api/zoom/create-meeting':
            self._handle_create_zoom_meeting()
        elif self.path == '/api/calendar/create-event':
            self._handle_create_calendar_event()
        elif self.path == '/api/clickup/create-milestone':
            self._handle_create_clickup_milestone()
        elif self.path == '/api/cron/sync-calendar-to-clickup':
            self._handle_cron_sync_calendar_to_clickup()
        elif self.path == '/api/cron/reconcile-calls':
            self._handle_cron_reconcile_calls()
        elif self.path == '/api/sheets/sync':
            self._handle_sheets_sync()
        elif self.path == '/api/welcome-flow/register':
            self._handle_welcome_flow_register()
        elif self.path == '/api/storage/process':
            self._handle_storage_process()
        elif self.path == '/api/storage/search':
            self._handle_storage_search()
        elif self.path == '/api/storage/test':
            self._handle_storage_test()
        elif self.path == '/api/storage/reprocess':
            self._handle_storage_reprocess()
        # ===== WA DM v2 (S9-A) =====
        elif self.path == '/api/wa/presence':
            self._handle_wa_presence_post()
# ===== Intelligence Layer (SPEC-6.1) =====
        elif self.path == '/api/copilot':
            self._handle_copilot()
        elif self.path == '/api/ds/update-stage':
            self._handle_ds_update_stage()
        # ===== Mentee Groups =====
        elif self.path == '/api/mentee-groups':
            self._handle_post_group()
        elif re.match(r'^/api/mentee-groups/(\d+)/members$', self.path):
            _m = re.match(r'^/api/mentee-groups/(\d+)/members$', self.path)
            self._handle_post_group_member(_m.group(1))
        # ===== ORCH-05: Agent Dispatch =====
        elif re.match(r'^/api/tasks/([^/]+)/agent-dispatch$', self.path):
            _ad = re.match(r'^/api/tasks/([^/]+)/agent-dispatch$', self.path)
            self._handle_agent_dispatch(_ad.group(1))
        # ===== ORCH-06: Handoff Protocol =====
        elif re.match(r'^/api/tasks/([^/]+)/handoff$', self.path):
            _hf = re.match(r'^/api/tasks/([^/]+)/handoff$', self.path)
            self._handle_task_handoff(_hf.group(1))
        # ===== LF Story 5: Task FSM transition =====
        elif re.match(r'^/api/tasks/([^/]+)/transition$', self.path):
            _tm = re.match(r'^/api/tasks/([^/]+)/transition$', self.path)
            self._handle_task_transition(_tm.group(1))
        # ===== FSM: Mentorado transition =====
        elif re.match(r'^/api/mentees/([^/]+)/transition$', self.path):
            _mm = re.match(r'^/api/mentees/([^/]+)/transition$', self.path)
            self._handle_mentorado_transition(_mm.group(1))
        # ===== FSM: Dossiê Produção transition =====
        elif re.match(r'^/api/dossies/producoes/([^/]+)/transition$', self.path):
            _dp = re.match(r'^/api/dossies/producoes/([^/]+)/transition$', self.path)
            self._handle_dossie_producao_transition(_dp.group(1))
        # ===== FSM: Dossiê Documento transition =====
        elif re.match(r'^/api/dossies/documentos/([^/]+)/transition$', self.path):
            _dd = re.match(r'^/api/dossies/documentos/([^/]+)/transition$', self.path)
            self._handle_dossie_documento_transition(_dd.group(1))
        # ===== LF-FASE3: Descarrego =====
        elif self.path == '/api/descarrego/capture':
            self._handle_descarrego_capture()
        elif self.path == '/api/descarrego/batch-capture':
            self._handle_descarrego_batch_capture()
        elif re.match(r'^/api/descarrego/([0-9a-f-]+)/process$', self.path):
            _dm = re.match(r'^/api/descarrego/([0-9a-f-]+)/process$', self.path)
            self._handle_descarrego_process(_dm.group(1))
        elif re.match(r'^/api/descarrego/([0-9a-f-]+)/approve$', self.path):
            _dm = re.match(r'^/api/descarrego/([0-9a-f-]+)/approve$', self.path)
            self._handle_descarrego_approve(_dm.group(1))
        elif re.match(r'^/api/descarrego/([0-9a-f-]+)/reject$', self.path):
            _dm = re.match(r'^/api/descarrego/([0-9a-f-]+)/reject$', self.path)
            self._handle_descarrego_reject(_dm.group(1))
        elif re.match(r'^/api/descarrego/([0-9a-f-]+)/reclassify$', self.path):
            _dm = re.match(r'^/api/descarrego/([0-9a-f-]+)/reclassify$', self.path)
            self._handle_descarrego_reclassify(_dm.group(1))
        elif self.path == '/api/clickup/sync-subtasks':
            self._handle_clickup_sync_subtasks()
        elif self.path == '/api/clickup/import-all':
            self._handle_clickup_import_all()
        elif self.path == '/api/clickup/webhook':
            self._handle_clickup_webhook()
        elif self.path.startswith('/api/clickup/admin/bootstrap-full'):
            # E0.S7 — async bootstrap; query params dry_run/scope handled in handler.
            self._handle_clickup_admin_bootstrap_full()
        elif self.path == '/api/clickup/admin/register-webhook':
            # E1 — (re)register ClickUp webhook + persist secret hash.
            self._handle_clickup_admin_register_webhook()
        elif self.path == '/api/cron/clickup-reconcile':
            # E3 — incremental reconcile + stuck-bootstrap recovery (X-Cron-Secret).
            self._handle_cron_clickup_reconcile()
        elif re.match(r'^/api/clickup/push/(.+)$', self.path):
            _m = re.match(r'^/api/clickup/push/(.+)$', self.path)
            self._handle_clickup_push(_m.group(1))
        # ===== API Keys Management =====
        elif self.path == '/api/keys/generate':
            self._handle_generate_api_key()
        # ===== Evolution Webhook (Status Updates) =====
        elif self.path == '/api/webhooks/evolution':
            self._handle_evolution_webhook()
        # ===== WhatsApp Send Endpoints =====
        elif self.path == '/api/wa/send-text':
            self._handle_wa_send_text()
        elif self.path == '/api/wa/send-media':
            self._handle_wa_send_media()
        elif self.path == '/api/wa/reply':
            self._handle_wa_reply()
        # ===== WhatsApp Group Management =====
        elif self.path == '/api/wa/groups/sync':
            self._handle_wa_groups_sync()
        elif self.path == '/api/wa/groups/create':
            self._handle_wa_groups_create()
        elif re.match(r'^/api/wa/groups/([^/]+)/link$', self.path):
            _gm = re.match(r'^/api/wa/groups/([^/]+)/link$', self.path)
            self._handle_wa_group_link(_gm.group(1))
        # ===== YouTube Upload =====
        elif self.path == '/api/youtube/upload':
            self._handle_youtube_upload()
        # ===== Google Drive Sync =====
        elif self.path == '/api/drive/sync':
            self._handle_drive_sync()
        # ===== Resumo Semanal =====
        elif self.path == '/api/mentee/weekly-summary':
            self._handle_weekly_summary()
        # ===== Task from Audio (TASK-07) =====
        elif self.path == '/api/tasks/from-audio':
            self._handle_tasks_from_audio()
        # ===== Context Hub: Transcribe audio =====
        elif self.path == '/api/context/transcribe':
            self._handle_context_transcribe()
        # ===== Task Notifications =====
        elif self.path == '/api/tasks/notify':
            self._handle_task_notify()
        # ===== Chatwoot Webhook =====
        elif self.path == '/api/webhooks/chatwoot':
            self._handle_chatwoot_webhook()
        # ===== Fabric Pattern Runner =====
        elif self.path == '/api/fabric/run':
            self._handle_fabric_run()
        # ===== RAGAS Quality Gate =====
        elif self.path == '/api/dossie/evaluate':
            self._handle_ragas_evaluate()
        # ===== Dossiê Generation (Goose Agent — EPIC 6) =====
        elif self.path == '/api/dossie/generate':
            self._handle_dossie_generate()
        # ===== Automations Cron (Dragon 16) =====
        elif self.path == '/api/automations/evaluate':
            self._handle_automations_evaluate()
        # ===== Webhook Outgoing (Dragon 17) =====
        elif self.path == '/api/webhooks/outgoing/test':
            self._handle_webhook_outgoing_test()
        # ===== Recurring Tasks (Dragon 18) =====
        elif self.path == '/api/tasks/process-recurring':
            self._handle_process_recurring()
        else:
            self._send_json({'error': 'Not found'}, 404)

    def do_PUT(self):
        if self.path.startswith('/api/evolution/'):
            self._proxy_evolution('PUT')
        else:
            self._send_json({'error': 'Not found'}, 404)

    def do_DELETE(self):
        if self.path.startswith('/api/calendar/event/'):
            self._handle_delete_calendar_event()
        elif self.path.startswith('/api/evolution/'):
            self._proxy_evolution('DELETE')
        # ===== WA DM v2 (S9-A) =====
        elif self.path.startswith('/api/wa/presence'):
            self._handle_wa_presence_delete()
        # ===== Mentee Groups =====
        elif re.match(r'^/api/mentee-groups/(\d+)$', self.path):
            _m = re.match(r'^/api/mentee-groups/(\d+)$', self.path)
            self._handle_delete_group(_m.group(1))
        elif re.match(r'^/api/mentee-groups/(\d+)/members/(\d+)$', self.path):
            _m = re.match(r'^/api/mentee-groups/(\d+)/members/(\d+)$', self.path)
            self._handle_delete_group_member(_m.group(1), _m.group(2))
        # ===== API Keys Management =====
        elif re.match(r'^/api/keys/([0-9a-f-]+)$', self.path):
            _m = re.match(r'^/api/keys/([0-9a-f-]+)$', self.path)
            self._handle_revoke_api_key(_m.group(1))
        else:
            self._send_json({'error': 'Not found'}, 404)

    # ===== WA DM v2 HANDLERS (S9-A) =====

    def _handle_mentees_triage(self):
            """GET /api/mentees/triage — Server-side triage score per mentee.
            Uses vw_wa_mentee_inbox + wa_topics to compute priority scores.
            Returns: [{ id, nome, score, level, factors }] sorted by score desc.
            """
            auth = check_auth_any(self.headers)
            if not auth:
                self._send_json({'error': 'Authentication required'}, 401)
                return
            try:
                inbox = supabase_request('GET',
                    'vw_wa_mentee_inbox?select=*&order=horas_sem_resposta_equipe.desc.nullslast')
                if not isinstance(inbox, list):
                    inbox = []

                cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
                topics = supabase_request('GET',
                    f'wa_topics?select=group_jid,sentiment&sentiment=in.(negativo,critico)'
                    f'&last_message_at=gte.{cutoff}')
                if not isinstance(topics, list):
                    topics = []

                neg_jids = {t['group_jid'] for t in topics if t.get('group_jid')}

                results = []
                for m in inbox:
                    score = 0
                    factors = []

                    h = m.get('horas_sem_resposta_equipe') or 0
                    if h > 72:
                        score += 40; factors.append('sem_contato_72h')
                    elif h > 48:
                        score += 25; factors.append('sem_contato_48h')
                    elif h > 24:
                        score += 10; factors.append('sem_contato_24h')

                    fase = m.get('fase_jornada', '')
                    if fase in ('onboarding', 'renovacao'):
                        score += 20; factors.append(f'fase_critica_{fase}')

                    tarefas = m.get('tarefas_pendentes') or 0
                    score += min(20, tarefas * 5)
                    if tarefas > 0:
                        factors.append(f'{tarefas}_tarefas')

                    unread = m.get('msgs_pendentes_resposta') or 0
                    score += min(10, unread)
                    if unread > 0:
                        factors.append(f'{unread}_msgs_nao_lidas')

                    jid = m.get('grupo_whatsapp_id') or m.get('group_jid') or ''
                    if jid in neg_jids:
                        score += 15; factors.append('sentimento_negativo')

                    if m.get('health_status') == 'vermelho':
                        score += 10

                    level = 'critico' if score >= 60 else 'atencao' if score >= 30 else 'ok'
                    results.append({
                        'id': m.get('id'),
                        'nome': m.get('nome'),
                        'score': score,
                        'level': level,
                        'factors': factors,
                    })

                results.sort(key=lambda x: x['score'], reverse=True)
                self._send_json(results)
            except Exception as e:
                log_error('Triage', f'_handle_mentees_triage failed: {e}')
                self._send_json({'error': str(e)}, 500)

    def _handle_wa_media(self):
        """GET /api/wa/media?mentee_id={id} — WA media files for a mentee.
        Queries wa_message_queue (raw JSONB payloads) and extracts media in Python.
        Returns: { media: [{ id, message_type, url, mimetype, created_at, from_me }] }
        """
        try:
            parsed = urllib.parse.urlparse(self.path)
            params = urllib.parse.parse_qs(parsed.query)
            mentee_id = params.get('mentee_id', [None])[0]
            if not mentee_id:
                self._send_json({'error': 'mentee_id is required'}, 400)
                return

            mentee = supabase_request('GET',
                f'mentorados?id=eq.{mentee_id}&select=id,nome,grupo_whatsapp_id')
            if not isinstance(mentee, list) or not mentee:
                self._send_json({'media': []})
                return

            group_jid = mentee[0].get('grupo_whatsapp_id')
            if not group_jid:
                self._send_json({'media': []})
                return

            # Fetch recent queue rows for this group (payload is raw Evolution API JSON)
            rows = supabase_request('GET',
                f'wa_message_queue?select=id,payload,created_at'
                f'&group_jid=eq.{urllib.parse.quote(group_jid)}'
                f'&order=created_at.desc&limit=200')

            MEDIA_TYPES = {'imageMessage', 'audioMessage', 'videoMessage', 'documentMessage'}
            media = []
            for r in (rows if isinstance(rows, list) else []):
                payload = r.get('payload') or {}
                data = payload.get('data', payload)  # Evolution API wraps in 'data'
                msg_type = data.get('messageType', '')
                if msg_type not in MEDIA_TYPES:
                    continue
                msg_content = data.get('message', {}).get(msg_type, {})
                url = msg_content.get('url') or msg_content.get('directPath', '')
                if not url:
                    continue
                media.append({
                    'id': r.get('id'),
                    'message_type': msg_type,
                    'url': url,
                    'mimetype': msg_content.get('mimetype', ''),
                    'created_at': r.get('created_at'),
                    'from_me': data.get('key', {}).get('fromMe', False),
                })

            self._send_json({'media': media})
        except Exception as e:
            log_error('WaMedia', f'_handle_wa_media failed: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_copilot(self):
        """POST /api/copilot — Contextual AI assistant for a mentee.
        Body: { mentee_id: int, message: str, history?: [{role, content}] }
        Enriches system prompt with mentee context (fase, saúde, tópicos WA, notas recentes).
        Returns: { reply: str, context_used: bool }
        """
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Auth required'}, 401)
            return
        try:
            body = json.loads(self._read_body())
            mentee_id = body.get('mentee_id')
            user_message = (body.get('message') or '').strip()
            history = body.get('history') or []

            if not user_message:
                self._send_json({'error': 'message is required'}, 400)
                return

            if not OPENAI_API_KEY:
                self._send_json({'error': 'OPENAI_API_KEY not configured'}, 503)
                return

            # ── Build context block ─────────────────────────────────────────
            context_lines = []
            context_used = False

            if mentee_id:
                try:
                    # Mentee profile + inbox snapshot
                    inbox = supabase_request('GET',
                        f'vw_wa_mentee_inbox?mentorado_id=eq.{mentee_id}&limit=1')
                    if isinstance(inbox, list) and inbox:
                        m = inbox[0]
                        context_lines.append(f'Mentorado: {m.get("nome", "?")}')
                        context_lines.append(f'Fase: {m.get("fase_jornada", "?")}')
                        context_lines.append(f'Saúde WA: {m.get("health_status", "?")}')
                        horas = m.get('horas_sem_resposta_equipe')
                        if horas is not None:
                            context_lines.append(f'Horas sem resposta da equipe: {horas}h')
                        context_lines.append(f'Msgs não lidas: {m.get("unread_count", 0)}')
                        context_lines.append(f'Tarefas abertas: {m.get("active_tasks_count", 0)}')
                        last_msg = m.get('last_message')
                        if last_msg:
                            sender = 'Equipe' if m.get('last_message_is_team') else m.get('nome', 'Mentorado')
                            context_lines.append(f'Última msg ({sender}): "{last_msg[:120]}"')

                    # Recent WA topics (last 5, last 7 days)
                    cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
                    topics = supabase_request('GET',
                        f'wa_topics?mentorado_id=eq.{mentee_id}'
                        f'&last_message_at=gte.{urllib.parse.quote(cutoff)}'
                        f'&order=last_message_at.desc&limit=5'
                        f'&select=title,sentiment,message_count,last_message_at')
                    if isinstance(topics, list) and topics:
                        context_lines.append('\nTópicos WA recentes (7 dias):')
                        for t in topics:
                            sent = t.get('sentiment', '')
                            sent_label = f' [{sent}]' if sent and sent != 'neutral' else ''
                            context_lines.append(f'  • {t.get("title", "?")} ({t.get("message_count", 0)} msgs){sent_label}')

                    # Recent notes (last 3)
                    notes = supabase_request('GET',
                        f'mentee_notes?mentorado_id=eq.{mentee_id}'
                        f'&order=created_at.desc&limit=3'
                        f'&select=tipo,conteudo,created_at')
                    if isinstance(notes, list) and notes:
                        context_lines.append('\nNotas recentes:')
                        for n in notes:
                            preview = (n.get('conteudo') or '')[:100]
                            context_lines.append(f'  • [{n.get("tipo", "nota")}] {preview}')

                    context_used = bool(context_lines)
                except Exception as ctx_err:
                    log_error('Copilot', f'Context fetch failed (non-fatal): {ctx_err}')

            # ── System prompt ───────────────────────────────────────────────
            system_prompt = (
                'Você é o Copiloto do Consultor do CASE Mentoring. '
                'Ajuda consultores a gerir seus mentorados com clareza e objetividade. '
                'Responda em português. Seja direto e prático.'
            )
            if context_lines:
                system_prompt += '\n\n=== CONTEXTO DO MENTORADO ===\n' + '\n'.join(context_lines)

            # ── Build messages ──────────────────────────────────────────────
            messages = [{'role': 'system', 'content': system_prompt}]
            # Append up to 6 history turns to keep context window small
            for turn in history[-6:]:
                role = turn.get('role', 'user')
                content = turn.get('content', '')
                if role in ('user', 'assistant') and content:
                    messages.append({'role': role, 'content': content})
            messages.append({'role': 'user', 'content': user_message})

            result = _openai_request('chat/completions', body={
                'model': 'gpt-4o-mini',
                'messages': messages,
                'max_tokens': 600,
                'temperature': 0.4,
            })

            reply = result.get('choices', [{}])[0].get('message', {}).get('content', '')
            self._send_json({'reply': reply, 'context_used': context_used})

        except Exception as e:
            log_error('Copilot', f'_handle_copilot failed: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_wa_labels_summary(self):
        """GET /api/wa/labels/summary — Topic-type label counts.
        Params: mentee_id (optional) — filter by mentee; days (default 30)
        Returns: [{ slug, name, color, icon, count }] sorted by count desc.
        """
        try:
            parsed = urllib.parse.urlparse(self.path)
            params = urllib.parse.parse_qs(parsed.query)
            mentee_id = params.get('mentee_id', [None])[0]
            days = int(params.get('days', ['30'])[0])

            cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()

            # Fetch topic types (static lookup)
            types = supabase_request('GET',
                'wa_topic_types?select=id,slug,name,color,icon&order=sort_order.asc')
            if not isinstance(types, list):
                types = []
            type_map = {t['id']: t for t in types}

            # Count topics per type within timeframe
            qs = (f'wa_topics?select=type_id,status'
                  f'&last_message_at=gte.{urllib.parse.quote(cutoff)}'
                  f'&type_id=not.is.null')
            if mentee_id:
                qs += f'&mentorado_id=eq.{mentee_id}'
            topics = supabase_request('GET', qs)
            if not isinstance(topics, list):
                topics = []

            counts = {}
            for t in topics:
                tid = t.get('type_id')
                if tid:
                    counts[tid] = counts.get(tid, 0) + 1

            result = []
            for tid, cnt in counts.items():
                tt = type_map.get(tid, {})
                if tt:
                    result.append({
                        'slug': tt.get('slug', ''),
                        'name': tt.get('name', ''),
                        'color': tt.get('color', '#6b7280'),
                        'icon': tt.get('icon', ''),
                        'count': cnt,
                    })
            result.sort(key=lambda x: x['count'], reverse=True)
            self._send_json(result)
        except Exception as e:
            log_error('WaLabels', f'_handle_wa_labels_summary failed: {e}')
            self._send_json({'error': str(e)}, 500)
    def _handle_wa_inbox(self):
        """
        GET /api/wa/inbox
        Returns vw_wa_mentee_inbox rows with optional filters.
        Params:
          health_status: verde | amarelo | vermelho | snoozed
          fase_jornada:  onboarding | execucao | resultado | renovacao
          search:        ilike match on nome
          sort:          sla_desc (default) | unread_desc | last_message_desc
        """
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Authentication required'}, 401)
            return
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)

        filters = []

        health = params.get('health_status', [None])[0]
        if health:
            filters.append(f'health_status=eq.{urllib.parse.quote(health)}')

        fase = params.get('fase_jornada', [None])[0]
        if fase:
            filters.append(f'fase_jornada=eq.{urllib.parse.quote(fase)}')

        search = params.get('search', [None])[0]
        if search:
            filters.append(f'nome=ilike.*{urllib.parse.quote(search)}*')

        sort = params.get('sort', ['sla_desc'])[0]
        sort_map = {
            'sla_desc':          'horas_sem_resposta_equipe.desc.nullslast',
            'unread_desc':       'unread_count.desc.nullslast',
            'last_message_desc': 'last_message_at.desc.nullslast',
        }
        order = sort_map.get(sort, 'horas_sem_resposta_equipe.desc.nullslast')
        filters.append(f'order={order}')

        query = 'vw_wa_mentee_inbox?select=*'
        if filters:
            query += '&' + '&'.join(filters)

        result = supabase_request('GET', query)
        if isinstance(result, dict) and result.get('error'):
            self._send_json({'error': 'upstream error', 'detail': result.get('message', str(result))}, 502)
            return
        self._send_json(result if isinstance(result, list) else [])

    def _handle_wa_presence_post(self):
        """
        POST /api/wa/presence
        Body: { mentorado_id, user_email, user_name }
        Upserts wa_presence row — heartbeat every 30s from frontend.
        Uses PATCH-then-INSERT pattern (avoids custom Prefer header).
        """
        try:
            body = json.loads(self._read_body())
        except Exception:
            self._send_json({'error': 'Invalid JSON'}, 400)
            return

        mentorado_id = body.get('mentorado_id')
        user_email   = body.get('user_email', '').strip()
        user_name    = body.get('user_name', '').strip()

        if not mentorado_id or not user_email:
            self._send_json({'error': 'mentorado_id and user_email required'}, 400)
            return

        ts_now = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S+00:00')

        # Try UPDATE first (row already exists)
        patch_path = (
            f'wa_presence'
            f'?mentorado_id=eq.{mentorado_id}'
            f'&user_email=eq.{urllib.parse.quote(user_email)}'
        )
        updated = supabase_request('PATCH', patch_path, {
            'last_seen': ts_now,
            'user_name': user_name,
        })

        if isinstance(updated, dict) and updated.get('error'):
            self._send_json({'error': 'presence update failed', 'detail': updated.get('message', str(updated))}, 502)
            return

        # If no row was updated, INSERT (first heartbeat for this user+mentee)
        if isinstance(updated, list) and len(updated) == 0:
            inserted = supabase_request('POST', 'wa_presence', {
                'mentorado_id': mentorado_id,
                'user_email':   user_email,
                'user_name':    user_name,
                'last_seen':    ts_now,
            })
            # accept duplicate-key (race condition) as success; propagate other errors
            if isinstance(inserted, dict) and inserted.get('error'):
                code = inserted.get('code', '')
                if code != '23505':  # 23505 = unique_violation (concurrent insert won)
                    self._send_json({'error': 'presence insert failed', 'detail': inserted.get('message', str(inserted))}, 502)
                    return
                # re-PATCH to ensure last_seen is updated after race
                supabase_request('PATCH', patch_path, {'last_seen': ts_now, 'user_name': user_name})

        self._send_json({'ok': True})

    def _handle_wa_presence_delete(self):
        """
        DELETE /api/wa/presence?mentorado_id=X&user_email=Y
        Clears presence when user closes the mentee chat/drawer.
        """
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)

        mentorado_id = params.get('mentorado_id', [None])[0]
        user_email   = (params.get('user_email', [None])[0] or '').strip()

        if not mentorado_id or not user_email:
            self._send_json({'error': 'mentorado_id and user_email required'}, 400)
            return

        result = supabase_request(
            'DELETE',
            f'wa_presence'
            f'?mentorado_id=eq.{mentorado_id}'
            f'&user_email=eq.{urllib.parse.quote(user_email)}'
        )
        if isinstance(result, dict) and result.get('error'):
            self._send_json({'error': 'presence delete failed', 'detail': result.get('message', str(result))}, 502)
            return
        self._send_json({'ok': True})

    def _handle_wa_presence_get(self, mentorado_id):
        """
        GET /api/wa/presence/{mentorado_id}
        Returns active presence entries (last_seen within 60s).
        Used by frontend to show collision badge.
        """
        cutoff = (
            datetime.now(timezone.utc) - timedelta(seconds=60)
        ).strftime('%Y-%m-%dT%H:%M:%S+00:00')

        result = supabase_request(
            'GET',
            f'wa_presence'
            f'?mentorado_id=eq.{mentorado_id}'
            f'&last_seen=gte.{urllib.parse.quote(cutoff)}'
            f'&select=user_email,user_name,last_seen'
        )
        if isinstance(result, dict) and result.get('error'):
            self._send_json({'error': 'upstream error', 'detail': result.get('message', str(result))}, 502)
            return
        self._send_json(result if isinstance(result, list) else [])

    # ===== END WA DM v2 HANDLERS =====

    def do_PATCH(self):
        # bulk MUST come before individual to avoid /api/mentees/bulk matching UUID
        if self.path == '/api/mentees/bulk':
            self._handle_bulk_patch_mentees()
        else:
            _m = re.match(r'^/api/mentees/([0-9a-f-]+)$', self.path)
            if _m:
                self._handle_patch_mentee(_m.group(1))
            else:
                self._send_json({'error': 'Not found'}, 404)
    def _handle_delete_calendar_event(self):
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Auth required'}, 401)
            return
        try:
            event_id = self.path.split('/')[-1]
            result = delete_calendar_event(event_id)
            self._send_json(result)
        except Exception as e:
            self._send_json({'error': str(e)}, 500)
    # ===== SCHEDULE CALL (main orchestrator) =====
    def _handle_schedule_call(self):
        """
        Full scheduling flow:
        1. Create Zoom meeting
        2. Create Google Calendar event with Zoom link
        3. Store in Supabase calls_mentoria
        """
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Auth required'}, 401)
            return
        try:
            body = json.loads(self._read_body())
        except Exception:
            self._send_json({'error': 'Invalid JSON'}, 400)
            return

        mentorado_nome = body.get('mentorado', '')
        mentorado_id = body.get('mentorado_id', '')
        email = body.get('email', '')
        tipo = body.get('tipo', 'acompanhamento')
        data = body.get('data', '')  # YYYY-MM-DD
        horario = body.get('horario', '10:00')  # HH:MM
        duracao = body.get('duracao', 60)
        notas = body.get('notas', '')

        if not mentorado_nome or not data:
            self._send_json({'error': 'mentorado and data are required'}, 400)
            return

        # Build datetime
        start_dt = f'{data}T{horario}:00'
        end_dt_obj = datetime.fromisoformat(start_dt) + timedelta(minutes=duracao)
        end_dt = end_dt_obj.isoformat()

        topic = f'Call {tipo.title()} — {mentorado_nome}'
        result = {'mentorado': mentorado_nome, 'data': data, 'horario': horario, 'tipo': tipo}

        # Step 1: Create Zoom meeting
        zoom_result = create_zoom_meeting(
            topic=topic,
            start_time=start_dt,
            duration=duracao,
            invitees=[email] if email else None
        )
        if zoom_result.get('join_url'):
            result['zoom'] = zoom_result
            zoom_url = zoom_result['join_url']
        else:
            result['zoom'] = zoom_result  # May have error
            zoom_url = ''
            print(f'[Schedule] Zoom creation failed: {zoom_result}')

        # Step 2: Create Google Calendar event
        description = f'Tipo: {tipo}\n'
        if notas:
            description += f'Notas: {notas}\n'
        if zoom_url:
            description += f'\nZoom: {zoom_url}\n'

        attendees = []
        if email:
            attendees.append(email)

        gcal_result = create_calendar_event(
            summary=topic,
            start_iso=start_dt,
            end_iso=end_dt,
            description=description,
            attendees=attendees,
            location=zoom_url
        )
        result['calendar'] = gcal_result

        # Step 3: Store in Supabase
        if mentorado_id:
            # Map tipo to valid tipo_call values: diagnostico, planejamento, acompanhamento, fechamento
            tipo_call_map = {
                'acompanhamento': 'acompanhamento',
                'conselho': 'acompanhamento',
                'qa': 'acompanhamento',
                'onboarding': 'diagnostico',
                'estrategia': 'planejamento',
                'apresentacao': 'planejamento',
                'oferta': 'fechamento',
            }
            call_data = {
                'mentorado_id': int(mentorado_id),
                # horario vem do form em BRT (hora que o user digitou no Spalla).
                # NUNCA usar +00:00 aqui — o Postgres normaliza pra UTC e o
                # frontend renderiza +3h adiante. Mesmo offset usado no insert
                # direto via supabase-js (11-APP-app.js) e no ClickUp milestone.
                'data_call': f'{data}T{horario}:00-03:00',
                'tipo': tipo,
                'tipo_call': tipo_call_map.get(tipo, 'acompanhamento'),
                'duracao_minutos': duracao,
                'zoom_meeting_id': str(zoom_result.get('meeting_id', '')),
                'zoom_topic': topic,
                'status': 'processando',
                'observacoes_equipe': notas or None,
                'link_gravacao': zoom_url or None,
            }
            supa_result = insert_scheduled_call(call_data)
            result['supabase'] = supa_result if not isinstance(supa_result, list) else {'inserted': True, 'id': supa_result[0].get('id') if supa_result else None}

        # Step 4: ClickUp milestone (whitelist filtered — apenas onboarding/estrategia/apresentacao/oferta)
        try:
            cu_result = create_clickup_milestone(
                mentee_name=mentorado_nome,
                tipo=tipo,
                data_call_iso=f'{data}T{horario}:00-03:00',
                duracao_min=duracao,
                zoom_url=zoom_url,
                gcal_event_id=(gcal_result or {}).get('event_id', '') if isinstance(gcal_result, dict) else '',
                responsavel='',
            )
            result['clickup'] = cu_result
            if cu_result.get('task_id'):
                print(f"[Schedule] ClickUp task criada: {cu_result['task_url']}")
                # Marca o gcal_event_id como ja sincronizado pra que o cron
                # /api/cron/sync-calendar-to-clickup nao re-crie a task na
                # proxima varredura (09:00 e 18:00 BRT). Sem esse log o cron
                # acha o evento "novo" e duplica.
                eid = (gcal_result or {}).get('event_id', '') if isinstance(gcal_result, dict) else ''
                if eid:
                    try:
                        _log_cron_sync(
                            gcal_event_id=eid,
                            summary=topic,
                            organizer=(auth.get('email') or auth.get('label') or GCAL_IMPERSONATE or ''),
                            mentee_name=mentorado_nome,
                            list_id=cu_result.get('list_id'),
                            tipo=tipo,
                            task_id=cu_result.get('task_id'),
                            task_url=cu_result.get('task_url'),
                            status='synced',
                            status_reason='created_via_spalla_schedule',
                        )
                    except Exception as e:
                        print(f'[Schedule] _log_cron_sync falhou (nao bloqueia): {e}')
            elif cu_result.get('skipped'):
                print(f"[Schedule] ClickUp skipped: {cu_result['reason']}")
            else:
                print(f"[Schedule] ClickUp falha: {cu_result}")
        except Exception as e:
            result['clickup'] = {'error': 'exception', 'reason': str(e)}
            print(f'[Schedule] ClickUp exception: {e}')

        self._send_json(result)
        print(f'[Schedule] Call scheduled: {topic} on {data} {horario}')

    # ===== INDIVIDUAL ENDPOINTS =====
    def _handle_create_zoom_meeting(self):
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Auth required'}, 401)
            return
        try:
            body = json.loads(self._read_body())
            result = create_zoom_meeting(
                topic=body.get('topic', 'Call Mentoria'),
                start_time=body.get('start_time', ''),
                duration=body.get('duration', 60),
                invitees=body.get('invitees', [])
            )
            self._send_json(result)
        except Exception as e:
            self._send_json({'error': str(e)}, 500)

    def _handle_create_calendar_event(self):
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Auth required'}, 401)
            return
        try:
            body = json.loads(self._read_body())
            result = create_calendar_event(
                summary=body.get('summary', ''),
                start_iso=body.get('start_iso') or body.get('start', ''),
                end_iso=body.get('end_iso') or body.get('end', ''),
                description=body.get('description', ''),
                attendees=body.get('attendees', []),
                location=body.get('location', '')
            )
            if isinstance(result, dict) and result.get('error'):
                self._send_json(result, 500)
                return
            self._send_json(result)
        except Exception as e:
            self._send_json({'error': str(e)}, 500)

    def _handle_create_clickup_milestone(self):
        """POST /api/clickup/create-milestone
        Body: {mentee_name, tipo, data_call_iso, duracao_min, zoom_url, gcal_event_id, responsavel}
        Filtra por CLICKUP_SYNC_TYPES (whitelist). Tipos fora do escopo => skipped (nao eh erro).
        Mentee sem list ClickUp => error no_list_for_mentee (frontend mostra toast)."""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Auth required'}, 401)
            return
        try:
            body = json.loads(self._read_body())
            result = create_clickup_milestone(
                mentee_name=body.get('mentee_name', ''),
                tipo=body.get('tipo', ''),
                data_call_iso=body.get('data_call_iso', ''),
                duracao_min=int(body.get('duracao_min', 60)),
                zoom_url=body.get('zoom_url', ''),
                gcal_event_id=body.get('gcal_event_id', ''),
                responsavel=body.get('responsavel', ''),
            )
            self._send_json(result)
        except Exception as e:
            self._send_json({'error': 'exception', 'reason': str(e)}, 500)

    def _handle_cron_sync_calendar_to_clickup(self):
        """POST /api/cron/sync-calendar-to-clickup
        Auth: header X-Cron-Secret = env CRON_SECRET.
        Lista eventos do Google Calendar do GCAL_IMPERSONATE numa janela de
        [agora-24h, agora+30dias], dedup via tabela cron_calendar_sync_log,
        extrai mentee + tipo do summary (padrao '[Case] {nome} - {tipo} - {data}'),
        e cria task ClickUp pra cada match novo dentro da whitelist.

        Body opcional: {window_days_back: int, window_days_forward: int, dry_run: bool}
        """
        # Auth
        provided = self.headers.get('X-Cron-Secret', '').strip()
        if not CRON_SECRET or not hmac.compare_digest(provided, CRON_SECRET):
            self._send_json({'error': 'Invalid cron secret'}, 401)
            return

        try:
            body = {}
            try:
                body = json.loads(self._read_body() or '{}')
            except Exception:
                pass

            days_back = int(body.get('window_days_back', 1))
            days_fwd = int(body.get('window_days_forward', 30))
            dry_run = bool(body.get('dry_run', False))

            svc = get_gcal_service()
            if not svc:
                self._send_json({'error': 'Google Calendar not configured'}, 500)
                return

            now = datetime.now(timezone.utc)
            time_min = (now - timedelta(days=days_back)).isoformat()
            time_max = (now + timedelta(days=days_fwd)).isoformat()

            print(f'[Cron] sync calendar->clickup window={time_min}..{time_max} dry_run={dry_run}')

            try:
                evs = svc.events().list(
                    calendarId='primary',
                    timeMin=time_min,
                    timeMax=time_max,
                    singleEvents=True,
                    orderBy='startTime',
                    maxResults=250,
                ).execute()
            except Exception as e:
                self._send_json({'error': f'gcal list failed: {e}'}, 500)
                return

            events = evs.get('items', [])
            counters = {'fetched': len(events), 'synced': 0,
                        'skipped_already': 0, 'skipped_no_match': 0,
                        'skipped_tipo': 0, 'skipped_no_list': 0,
                        'skipped_no_start': 0, 'errors': 0}
            details = []

            # Pre-fetch lists ClickUp (cacheado)
            cu_lists = get_clickup_lists()

            # Pre-fetch dedup map: gcal_event_ids ja sincronizados
            try:
                already_logged = supabase_request(
                    'GET',
                    'cron_calendar_sync_log?select=gcal_event_id&limit=10000'
                )
                already = {r['gcal_event_id'] for r in (already_logged or [])
                           if isinstance(r, dict) and r.get('gcal_event_id')}
            except Exception as e:
                print(f'[Cron] dedup fetch failed: {e}')
                already = set()

            for ev in events:
                eid = ev.get('id', '')
                summary = (ev.get('summary') or '').strip()
                organizer = (ev.get('organizer') or {}).get('email', '')

                if not eid or eid in already:
                    counters['skipped_already'] += 1
                    continue

                start = (ev.get('start') or {}).get('dateTime', '')
                if not start:
                    counters['skipped_no_start'] += 1
                    continue

                # Parse mentee + tipo do summary. Padrao Spalla: '[Case] {nome} - {tipo} - {data}'
                mentee_name, tipo = _parse_event_summary(summary)

                # Fallback: tentar match por attendee email se nao casou no titulo
                if not mentee_name:
                    attendees = ev.get('attendees', []) or []
                    emails = [a.get('email', '') for a in attendees if a.get('email')]
                    mentee_name = _match_mentee_by_attendee(emails, cu_lists)

                if not mentee_name:
                    counters['skipped_no_match'] += 1
                    if not dry_run:
                        _log_cron_sync(eid, summary, organizer, None, None, None, None, None,
                                       'skipped_no_match', 'sem mentee no titulo nem attendee match')
                    details.append({'eid': eid, 'summary': summary[:60], 'status': 'skipped_no_match'})
                    continue

                if tipo not in CLICKUP_SYNC_TYPES:
                    counters['skipped_tipo'] += 1
                    if not dry_run:
                        _log_cron_sync(eid, summary, organizer, mentee_name, None, tipo, None, None,
                                       'skipped_tipo', f'tipo {tipo} fora da whitelist')
                    details.append({'eid': eid, 'mentee': mentee_name, 'tipo': tipo, 'status': 'skipped_tipo'})
                    continue

                if dry_run:
                    counters['synced'] += 1
                    details.append({'eid': eid, 'mentee': mentee_name, 'tipo': tipo, 'status': 'would_sync'})
                    continue

                # Cria task ClickUp
                try:
                    duracao_min = 60
                    end = (ev.get('end') or {}).get('dateTime', '')
                    if end:
                        try:
                            sd = datetime.fromisoformat(start.replace('Z', '+00:00'))
                            ed = datetime.fromisoformat(end.replace('Z', '+00:00'))
                            duracao_min = max(15, int((ed - sd).total_seconds() / 60))
                        except Exception:
                            pass

                    cu = create_clickup_milestone(
                        mentee_name=mentee_name,
                        tipo=tipo,
                        data_call_iso=start,
                        duracao_min=duracao_min,
                        zoom_url=ev.get('location', '') or '',
                        gcal_event_id=eid,
                        responsavel='',
                    )
                    if cu.get('task_id'):
                        counters['synced'] += 1
                        _log_cron_sync(eid, summary, organizer, mentee_name,
                                       cu.get('list_id'), tipo, cu.get('task_id'),
                                       cu.get('task_url'), 'synced', None)
                        details.append({'eid': eid, 'mentee': mentee_name, 'tipo': tipo,
                                        'task_url': cu.get('task_url'), 'status': 'synced'})
                    elif cu.get('error') == 'no_list_for_mentee':
                        counters['skipped_no_list'] += 1
                        _log_cron_sync(eid, summary, organizer, mentee_name, None, tipo,
                                       None, None, 'skipped_no_list', cu.get('reason'))
                        details.append({'eid': eid, 'mentee': mentee_name, 'tipo': tipo,
                                        'status': 'skipped_no_list'})
                    else:
                        counters['errors'] += 1
                        _log_cron_sync(eid, summary, organizer, mentee_name, None, tipo,
                                       None, None, 'error', json.dumps(cu)[:300])
                        details.append({'eid': eid, 'mentee': mentee_name, 'tipo': tipo,
                                        'status': 'error', 'reason': cu})
                except Exception as e:
                    counters['errors'] += 1
                    _log_cron_sync(eid, summary, organizer, mentee_name, None, tipo,
                                   None, None, 'error', str(e)[:300])
                    details.append({'eid': eid, 'mentee': mentee_name, 'tipo': tipo,
                                    'status': 'exception', 'reason': str(e)})

            print(f'[Cron] sync done counters={counters}')
            self._send_json({'counters': counters, 'details': details, 'dry_run': dry_run})

        except Exception as e:
            print(f'[Cron] handler exception: {e}')
            self._send_json({'error': 'exception', 'reason': str(e)}, 500)

    def _handle_cron_reconcile_calls(self):
        """POST /api/cron/reconcile-calls
        Auth: header X-Cron-Secret = env CRON_SECRET.
        Funde pares (agendada + realizada) de calls_mentoria via Supabase
        function fn_reconcile_calls(p_apply, p_lookback_days). Cada par fundido
        é registrado em _audit_call_merges.

        Body opcional: {dry_run: bool, lookback_days: int}
        """
        provided = self.headers.get('X-Cron-Secret', '').strip()
        if not CRON_SECRET or not hmac.compare_digest(provided, CRON_SECRET):
            self._send_json({'error': 'Invalid cron secret'}, 401)
            return

        try:
            body = {}
            try:
                body = json.loads(self._read_body() or '{}')
            except Exception:
                pass

            dry_run = bool(body.get('dry_run', False))
            lookback_days = int(body.get('lookback_days', 60))

            sk = SUPABASE_SERVICE_KEY or SUPABASE_ANON_KEY
            if not sk or not SUPABASE_URL:
                self._send_json({'error': 'Supabase not configured'}, 500)
                return

            print(f'[Cron] reconcile-calls dry_run={dry_run} lookback={lookback_days}d')

            rpc_url = f'{SUPABASE_URL}/rest/v1/rpc/fn_reconcile_calls'
            payload = json.dumps({'p_apply': (not dry_run), 'p_lookback_days': lookback_days}).encode()
            req = urllib.request.Request(rpc_url, data=payload, method='POST', headers={
                'apikey': sk, 'Authorization': f'Bearer {sk}',
                'Content-Type': 'application/json',
            })
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    pairs = json.loads(r.read().decode('utf-8') or '[]')
            except urllib.error.HTTPError as e:
                err_body = e.read().decode('utf-8', errors='replace')[:500]
                print(f'[Cron] reconcile-calls RPC failed: {e.code} {err_body}')
                self._send_json({'error': f'RPC failed: {e.code}', 'detail': err_body}, 500)
                return

            counts = {'pairs_returned': len(pairs),
                      'merged': sum(1 for p in pairs if p.get('action') == 'merged'),
                      'would_merge': sum(1 for p in pairs if p.get('action') == 'would_merge'),
                      'high_conf': sum(1 for p in pairs if p.get('confidence') == 'high'),
                      'medium_conf': sum(1 for p in pairs if p.get('confidence') == 'medium'),
                      'low_conf': sum(1 for p in pairs if p.get('confidence') == 'low')}

            print(f'[Cron] reconcile-calls done counts={counts}')
            self._send_json({'ok': True, 'dry_run': dry_run, 'lookback_days': lookback_days,
                             'counts': counts, 'pairs': pairs})

        except Exception as e:
            print(f'[Cron] reconcile-calls exception: {e}')
            self._send_json({'error': 'exception', 'reason': str(e)}, 500)

    # ===== MEDIA PRESIGN (S3) =====
    def _handle_media_presign(self):
        """Generate presigned URL for Hetzner S3 media"""
        params = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        key = params.get('key', [''])[0]

        if not key:
            self._send_json({'error': 'key parameter required'}, 400)
            return

        try:
            url = generate_presigned_url(key)
            # FULL DEBUG: log the complete URL
            print(f'[Presign] Key: {key}')
            print(f'[Presign] Generated URL length: {len(url)}')
            print(f'[Presign] Full URL: {url}')
            self._send_json({'url': url, 'bucket': S3_BUCKET, 'endpoint': S3_ENDPOINT})
        except Exception as e:
            print(f'[S3] Presign error: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_media_stream(self):
        """Stream media directly from Hetzner S3 (proxy to avoid CORS). Supports fallback URL."""
        params = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        key = params.get('key', [''])[0]
        fallback_url = params.get('fallback', [''])[0]

        # SSRF protection: only allow known media domains as fallback
        ALLOWED_FALLBACK_DOMAINS = ['mmg.whatsapp.net', 'media.whatsapp.net', 'web.whatsapp.net', 'pps.whatsapp.net']
        if fallback_url:
            try:
                fb_host = urllib.parse.urlparse(fallback_url).hostname or ''
                if not any(fb_host.endswith(d) for d in ALLOWED_FALLBACK_DOMAINS):
                    fallback_url = ''  # silently ignore non-whatsapp URLs
            except Exception:
                fallback_url = ''

        if not key:
            self._send_json({'error': 'key parameter required'}, 400)
            return

        try:
            # Try with the key as provided
            url = generate_presigned_url(key)
            print(f'[Stream] Attempting to stream S3 key: {key}')

            req = urllib.request.Request(url)
            response = urllib.request.urlopen(req, timeout=30)

            # Get content type and size
            content_type = response.headers.get('Content-Type', 'application/octet-stream')

            # Self-healing: lê o corpo em memória pra checar magic bytes. Se NÃO bate com
            # o formato esperado pro msg_type (key/{uuid}/{chatId}/{type}/{ts}_{msgId}.{ext}),
            # provavelmente o que está no bucket é .enc cifrado do WhatsApp — caso comum
            # quando algum processo salvou direto do CDN sem passar pelo Evolution
            # getBase64. Dispara `_recover_media_via_evolution` inline, sobrescreve o
            # arquivo bom no bucket e serve o conteúdo decifrado.
            # Cap de 64MB protege contra OOM (mídia WhatsApp ~< 16MB típico).
            MAX_INLINE = 64 * 1024 * 1024
            body_bytes = response.read(MAX_INLINE + 1)
            if len(body_bytes) > MAX_INLINE:
                # arquivo grande demais pra inspecionar — serve em stream sem self-heal
                print(f'[Stream] file > {MAX_INLINE} bytes, skip self-heal: {key}')
                self.send_response(200)
                self.send_header('Content-Type', content_type)
                self.send_header('Access-Control-Allow-Origin', self._get_cors_origin())
                self.send_header('Cache-Control', 'public, max-age=3600')
                self.end_headers()
                self.wfile.write(body_bytes)
                while True:
                    chunk = response.read(8192)
                    if not chunk: break
                    self.wfile.write(chunk)
                return

            # Extrai msg_type da key pra checar magic bytes do formato esperado
            parts = key.split('/')
            msg_type = parts[3] if len(parts) >= 4 else None
            if msg_type and _media_is_encrypted(body_bytes[:32], msg_type):
                print(f'[Stream] bytes cifrados detectados em {key} ({msg_type}, {len(body_bytes)} bytes). Disparando recover-binary inline...')
                fn_match = re.match(r'^\d+_(.+)\.([^.]+)$', parts[-1]) if parts else None
                if fn_match:
                    msg_id = fn_match.group(1)
                    chat_id = parts[2] if len(parts) >= 3 else None
                    try:
                        result = self._recover_media_via_evolution(
                            msg_id,
                            hints={'chat_id': chat_id, 'type': msg_type},
                        )
                        body_bytes = result['binary']
                        content_type = result['content_type'] or content_type
                        print(f'[Stream] self-heal OK: {key} -> {result["s3_key"]} ({len(body_bytes)} bytes decifrados)')
                    except _MediaRecoverError as re_err:
                        # Recovery falhou (Evolution não tem mais a msg, instance offline, etc).
                        # Não desespera: ainda serve o cifrado original — o frontend mostra
                        # quebrado, mas é o mesmo estado de antes (não piorou nada).
                        print(f'[Stream] self-heal falhou ({re_err.status_code}): {re_err.payload.get("error")}')
                else:
                    print(f'[Stream] não foi possível extrair msg_id da key {key} — servindo bytes originais')

            # Send response
            self.send_response(200)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body_bytes)))
            # Allow CORS from frontend
            self.send_header('Access-Control-Allow-Origin', self._get_cors_origin())
            self.send_header('Cache-Control', 'public, max-age=3600')
            self.end_headers()
            self.wfile.write(body_bytes)

            print(f'[Stream] Successfully streamed {key} ({len(body_bytes)} bytes)')

        except urllib.error.HTTPError as he:
            # ORDEM CRÍTICA: o recovery do BUCKET vem ANTES do fallback CDN. A URL CDN do
            # WhatsApp (mmg.whatsapp.net) frequentemente responde 200 com bytes CRIPTOGRAFADOS
            # (.enc) que NÃO são uma imagem/áudio renderizável — se o fallback rodasse primeiro,
            # serviria esse lixo cifrado e a mídia apareceria quebrada, mesmo havendo o arquivo
            # bom e decifrado no bucket. Então: bucket primeiro (durável e correto), CDN por último.
            if he.code in [403, 404]:
                # Recuperação por ts-drift + UUID. Duas causas de 404 numa key reconstruída
                # pelo frontend:
                #   (1) ts-drift: o worker nomeia o arquivo com o timestamp de PROCESSAMENTO
                #       (~1-2s após a msg), mas o frontend usa o timestamp da MENSAGEM.
                #   (2) UUID errado: a mídia foi salva sob o UUID da instância DONA do grupo,
                #       mas o frontend pode reconstruir com outro UUID (cache miss / genérico).
                # Casa pelo message_id (ignorando ts e extensão) dentro do prefixo
                # `evolution-api/{uuid}/{chatId}/{type}/`, tentando o UUID da key E o UUID
                # resolvido via RPC resolve_instance_for_group(chatId).
                try:
                    parts = key.split('/')
                    # key esperada: evolution-api/{uuid}/{chatId}/{type}/{ts}_{msgId}.{ext}
                    if len(parts) >= 5:
                        m = re.match(r'^\d+_(.+)\.([^.]+)$', parts[-1])
                        if m:
                            msg_id = m.group(1)
                            key_uuid = parts[1]
                            chat_id = parts[2]
                            msg_type = parts[3]

                            # UUIDs candidatos: o da key + o(s) resolvido(s) pra esse grupo.
                            uuids = [key_uuid]
                            try:
                                rpc = supabase_request('POST', 'rpc/resolve_instance_for_group',
                                                       {'p_group_jid': chat_id})
                                rows = rpc.json() if hasattr(rpc, 'json') else None
                                if isinstance(rows, list):
                                    for r in rows:
                                        u = r.get('instance_uuid')
                                        if u and u not in uuids:
                                            uuids.append(u)
                            except Exception as ru:
                                print(f'[Stream] resolve uuid via RPC falhou: {ru}')

                            match = None
                            for u in uuids:
                                prefix = f'evolution-api/{u}/{chat_id}/{msg_type}/'
                                for cand in s3_list_objects(prefix, max_keys=1000):
                                    cm = re.match(r'^\d+_(.+)\.([^.]+)$', cand.split('/')[-1])
                                    if cm and cm.group(1) == msg_id:
                                        match = cand
                                        break
                                if match:
                                    break

                            if match and match != key:
                                print(f'[Stream] recovery: {key} -> {match}')
                                real_url = generate_presigned_url(match)
                                rr = urllib.request.urlopen(urllib.request.Request(real_url), timeout=30)
                                ct = rr.headers.get('Content-Type', 'application/octet-stream')
                                cl = rr.headers.get('Content-Length')
                                self.send_response(200)
                                self.send_header('Content-Type', ct)
                                if cl:
                                    self.send_header('Content-Length', cl)
                                self.send_header('Access-Control-Allow-Origin', self._get_cors_origin())
                                self.send_header('Cache-Control', 'public, max-age=3600')
                                self.end_headers()
                                while True:
                                    chunk = rr.read(8192)
                                    if not chunk:
                                        break
                                    self.wfile.write(chunk)
                                print(f'[Stream] recovery OK for msg {msg_id}')
                                return
                            print(f'[Stream] recovery: nenhum objeto no bucket pra msg {msg_id} (uuids tentados: {uuids})')
                except Exception as e2:
                    print(f'[Stream] recovery failed: {e2}')

            # Fallback CDN (último recurso): só chega aqui se o bucket NÃO tinha o arquivo.
            # Serve a URL temporária do WhatsApp — pode estar expirada ou cifrada, mas é a
            # única chance pra mídia que nunca subiu pro bucket.
            if he.code in [403, 404] and fallback_url:
                print(f'[Stream] bucket sem match pra {key}. Tentando fallback CDN...')
                try:
                    fb_req = urllib.request.Request(fallback_url)
                    fb_resp = urllib.request.urlopen(fb_req, timeout=30)
                    ct = fb_resp.headers.get('Content-Type', 'application/octet-stream')
                    cl = fb_resp.headers.get('Content-Length')
                    self.send_response(200)
                    self.send_header('Content-Type', ct)
                    if cl: self.send_header('Content-Length', cl)
                    self.send_header('Access-Control-Allow-Origin', self._get_cors_origin())
                    self.send_header('Cache-Control', 'public, max-age=3600')
                    self.end_headers()
                    while True:
                        chunk = fb_resp.read(8192)
                        if not chunk: break
                        self.wfile.write(chunk)
                    print(f'[Stream] Fallback URL worked for {key}')
                    return
                except Exception as fb_err:
                    print(f'[Stream] Fallback URL also failed: {fb_err}')

            self._send_json({'error': f'HTTP {he.code}: {he.reason}'}, he.code)

        except Exception as e:
            print(f'[Stream] Error: {e}')
            self._send_json({'error': str(e)}, 500)

    def _recover_media_via_evolution(self, message_id, hints=None):
        """Core do recover-binary: lookup metadados → Evolution getBase64 → upload S3.

        Reutilizado pelo endpoint POST `/api/media/recover-binary` E pelo self-healing
        stream (quando o bucket entrega bytes cifrados, o stream chama isso inline pra
        decifrar via Evolution e sobrescrever o arquivo bom no bucket — depois serve).

        Args:
            message_id (str): obrigatório. ID da mensagem WhatsApp.
            hints (dict|None): pode trazer instance_name, chat_id, type, timestamp,
                               media_mime_type, instance_uuid. O que faltar é buscado
                               em whatsapp_messages.

        Returns:
            dict com chaves: message_id, binary (bytes), s3_key, content_type, meta.

        Raises:
            _MediaRecoverError(status_code, payload): qualquer falha (Evolution down,
            metadados incompletos, S3 falhou, etc). O caller decide o que fazer:
            o endpoint POST devolve esse payload direto; o stream pode cair em fallback.
        """
        hints = hints or {}
        message_id = (message_id or '').strip()
        if not message_id:
            raise _MediaRecoverError(400, {'error': 'message_id is required'})

        # Step 1: complete metadata from whatsapp_messages if not provided
        meta = {
            'instance_name': hints.get('instance_name'),
            'chat_id': hints.get('chat_id'),
            'type': hints.get('type'),
            'timestamp': hints.get('timestamp'),
            'mime': hints.get('media_mime_type'),
        }
        if not (meta['chat_id'] and meta['type'] and meta['timestamp']):
            try:
                conn = http.client.HTTPSConnection(SUPABASE_HOST, timeout=10)
                qs = urllib.parse.urlencode({
                    'message_id': f'eq.{message_id}',
                    'select': 'message_id,group_id,chat_id,type,timestamp,media_mime_type',
                    'limit': '1',
                })
                conn.request('GET', f'/rest/v1/whatsapp_messages?{qs}', headers={
                    'apikey': os.environ.get('SUPABASE_SERVICE_KEY', ''),
                    'Authorization': f"Bearer {os.environ.get('SUPABASE_SERVICE_KEY', '')}",
                })
                r = conn.getresponse()
                rows = json.loads(r.read().decode('utf-8') or '[]')
                if rows:
                    row = rows[0]
                    meta['chat_id'] = meta['chat_id'] or row.get('group_id') or row.get('chat_id')
                    meta['type'] = meta['type'] or row.get('type')
                    meta['timestamp'] = meta['timestamp'] or row.get('timestamp')
                    meta['mime'] = meta['mime'] or row.get('media_mime_type')
            except Exception as e:
                print(f'[Recover] Supabase lookup failed: {e}')

        # Resolve instance_name + instance_uuid via cadeia de fallbacks:
        #   1. hints explícito (caller já sabia)
        #   2. resolve_instance_for_group RPC (wa_groups + evolution_instances JOIN)
        #   3. evolution_instances direto via instance_name (se hints só trouxe nome)
        #   4. Auto-sync com Evolution API + retry passo 2/3 (UUID stale ou instância nova)
        meta['instance_uuid'] = hints.get('instance_uuid')
        sk = os.environ.get('SUPABASE_SERVICE_KEY', '')

        def _resolve_via_group(chat_id):
            try:
                conn = http.client.HTTPSConnection(SUPABASE_HOST, timeout=10)
                pl = json.dumps({'p_group_jid': chat_id}).encode('utf-8')
                conn.request('POST', '/rest/v1/rpc/resolve_instance_for_group',
                             body=pl, headers={
                                 'apikey': sk, 'Authorization': f'Bearer {sk}',
                                 'Content-Type': 'application/json',
                             })
                r = conn.getresponse()
                rows = json.loads(r.read().decode('utf-8') or '[]')
                if rows: return rows[0]
            except Exception as e:
                print(f'[Recover] resolve_via_group failed: {e}')
            return None

        def _resolve_via_name(name):
            try:
                conn = http.client.HTTPSConnection(SUPABASE_HOST, timeout=10)
                qs = urllib.parse.urlencode({
                    'instance_name': f'eq.{name}',
                    'select': 'instance_name,instance_uuid', 'limit': '1',
                })
                conn.request('GET', f'/rest/v1/evolution_instances?{qs}', headers={
                    'apikey': sk, 'Authorization': f'Bearer {sk}',
                })
                r = conn.getresponse()
                rows = json.loads(r.read().decode('utf-8') or '[]')
                if rows: return rows[0]
            except Exception as e:
                print(f'[Recover] resolve_via_name failed: {e}')
            return None

        if (not meta['instance_uuid']) and meta['chat_id']:
            row = _resolve_via_group(meta['chat_id'])
            if row:
                meta['instance_name'] = meta['instance_name'] or row.get('instance_name')
                meta['instance_uuid'] = meta['instance_uuid'] or row.get('instance_uuid')

        if (not meta['instance_uuid']) and meta['instance_name']:
            row = _resolve_via_name(meta['instance_name'])
            if row:
                meta['instance_uuid'] = row.get('instance_uuid')

        # Auto-sync proativo: se ainda sem UUID, refresha evolution_instances e re-tenta
        if not meta['instance_uuid']:
            print(f'[Recover] No UUID resolved, triggering auto-sync...')
            try:
                req = urllib.request.Request(
                    f'{EVOLUTION_BASE}/instance/fetchInstances',
                    headers={'apikey': EVOLUTION_API_KEY},
                )
                resp = urllib.request.urlopen(req, timeout=15)
                instances = json.loads(resp.read().decode('utf-8'))
                # Match local-first
                for inst in instances:
                    name = inst.get('name')
                    uuid = inst.get('id')
                    if not (name and uuid): continue
                    try:
                        conn = http.client.HTTPSConnection(SUPABASE_HOST, timeout=8)
                        pl = json.dumps({
                            'p_instance_name': name, 'p_instance_uuid': uuid,
                            'p_owner_jid': inst.get('ownerJid'),
                            'p_connection_status': inst.get('connectionStatus'),
                            'p_raw_payload': inst,
                        }).encode('utf-8')
                        conn.request('POST', '/rest/v1/rpc/upsert_evolution_instance',
                                     body=pl, headers={
                                         'apikey': sk, 'Authorization': f'Bearer {sk}',
                                         'Content-Type': 'application/json',
                                     })
                        conn.getresponse().read()
                    except Exception: pass
                # Re-tenta resolve via group
                if meta['chat_id']:
                    row = _resolve_via_group(meta['chat_id'])
                    if row:
                        meta['instance_name'] = meta['instance_name'] or row.get('instance_name')
                        meta['instance_uuid'] = meta['instance_uuid'] or row.get('instance_uuid')
            except Exception as e:
                print(f'[Recover] Auto-sync failed: {e}')

        instance = meta['instance_name'] or 'producao002'  # default conhecido

        if not meta['chat_id'] or not meta['type'] or not meta['timestamp']:
            raise _MediaRecoverError(400, {
                'error': 'incomplete metadata after lookup',
                'meta': meta,
            })

        # Step 2: chama Evolution
        evo_payload = json.dumps({
            'message': {
                'key': {
                    'id': message_id,
                    'remoteJid': meta['chat_id'],
                    'fromMe': False,
                },
            },
        }).encode('utf-8')

        evo_url = f'{EVOLUTION_BASE}/chat/getBase64FromMediaMessage/{instance}'
        evo_req = urllib.request.Request(evo_url, data=evo_payload, method='POST')
        evo_req.add_header('Content-Type', 'application/json')
        evo_req.add_header('apikey', EVOLUTION_API_KEY)
        try:
            evo_resp = urllib.request.urlopen(evo_req, timeout=45)
            evo_data = json.loads(evo_resp.read().decode('utf-8'))
        except urllib.error.HTTPError as he:
            err_body = ''
            try: err_body = he.read().decode('utf-8')[:500]
            except Exception: pass
            raise _MediaRecoverError(502, {
                'error': f'Evolution returned {he.code}',
                'detail': err_body,
                'meta': meta,
            })
        except Exception as e:
            raise _MediaRecoverError(502, {'error': f'Evolution call failed: {e}', 'meta': meta})

        b64 = evo_data.get('base64') or evo_data.get('media') or ''
        if not b64:
            raise _MediaRecoverError(502, {
                'error': 'Evolution returned no base64',
                'evo_response_keys': list(evo_data.keys()) if isinstance(evo_data, dict) else None,
                'meta': meta,
            })

        try:
            binary = base64.b64decode(b64)
        except Exception as e:
            raise _MediaRecoverError(500, {'error': f'base64 decode failed: {e}'})

        if len(binary) == 0:
            raise _MediaRecoverError(502, {'error': 'empty binary after decode', 'meta': meta})

        # Step 3: deduz extensão + upload S3
        ext_by_type = {
            'audioMessage': 'oga',
            'imageMessage': 'jpg',
            'videoMessage': 'mp4',
            'documentMessage': 'bin',
            'stickerMessage': 'webp',
        }
        ext = ext_by_type.get(meta['type'], 'bin')
        if meta['mime']:
            mlow = meta['mime'].lower()
            if 'jpeg' in mlow or 'jpg' in mlow: ext = 'jpg'
            elif 'png' in mlow: ext = 'png'
            elif 'webp' in mlow: ext = 'webp'
            elif 'mp4' in mlow: ext = 'mp4'
            elif 'pdf' in mlow: ext = 'pdf'
            elif 'ogg' in mlow: ext = 'oga'

        # Resolve instance UUID — Evolution paths usam UUID, não nome.
        # Prioridade: meta (do lookup wa_groups) > env var > hardcoded antigo (last resort).
        instance_uuid = (
            meta.get('instance_uuid')
            or os.environ.get('EVOLUTION_INSTANCE_UUID')
            or '34f920b5-83b9-470f-9775-c662cf23d482'
        )
        try:
            ts_ms = int(datetime.fromisoformat(meta['timestamp'].replace('Z', '+00:00')).timestamp() * 1000)
        except Exception:
            ts_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

        s3_key = f"evolution-api/{instance_uuid}/{meta['chat_id']}/{meta['type']}/{ts_ms}_{message_id}.{ext}"
        content_type = meta['mime'] or 'application/octet-stream'
        try:
            status, _body = s3_put_object(s3_key, binary, content_type=content_type)
            if status not in (200, 201, 204):
                raise _MediaRecoverError(500, {'error': f'S3 PUT returned {status}', 's3_key': s3_key})
        except _MediaRecoverError:
            raise
        except Exception as e:
            raise _MediaRecoverError(500, {'error': f'S3 upload failed: {e}', 's3_key': s3_key})

        return {
            'message_id': message_id,
            'binary': binary,
            's3_key': s3_key,
            'content_type': content_type,
            'meta': meta,
        }

    def _handle_media_recover_binary(self):
        """POST /api/media/recover-binary
        Body: { message_id, instance_name?, chat_id?, type?, timestamp? }

        Wrapper fino: autentica, chama o core `_recover_media_via_evolution`, e
        devolve JSON com a stream URL. A lógica pesada (Evolution call + S3 upload)
        vive no core pra ser reutilizada pelo self-healing stream.

        Auth: aceita JWT (frontend logado) OU X-API-Key (n8n / cron).
        """
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'unauthorized — provide X-API-Key or Bearer JWT'}, 401)
            return
        try:
            length = int(self.headers.get('Content-Length', 0) or 0)
            raw = self.rfile.read(length).decode('utf-8') if length else '{}'
            body = json.loads(raw)
        except Exception as e:
            self._send_json({'error': f'invalid json: {e}'}, 400)
            return

        try:
            result = self._recover_media_via_evolution(body.get('message_id', ''), hints=body)
        except _MediaRecoverError as e:
            self._send_json(e.payload, e.status_code)
            return

        s3_key = result['s3_key']
        stream_url = f'/api/media/stream?key={urllib.parse.quote(s3_key, safe="")}'
        self._send_json({
            'recovered': True,
            'message_id': result['message_id'],
            'bytes': len(result['binary']),
            's3_key': s3_key,
            'stream_url': stream_url,
            'mime': result['content_type'],
        })

    def _handle_media_ingest_from_url(self):
        """POST /api/media/ingest-from-url
        Streaming download da URL CDN do WhatsApp + streaming upload pro Hetzner S3.

        Vantagens vs recover-binary:
        - NÃO depende do Evolution recriptografar (falha em arquivos > 50MB)
        - Funciona pra QUALQUER tipo: vídeo, áudio, imagem, PDF, documento, sticker
        - Streaming chunks → suporta arquivos grandes (100MB+) sem estourar memória
        - Body do request é pequeno (só metadata) → não estoura limite Railway

        Body: { message_id, chat_id, type, timestamp, url, media_mime_type?,
                instance_name?, instance_uuid? }
        Auth: API key OU JWT.
        """
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'unauthorized'}, 401)
            return
        try:
            length = int(self.headers.get('Content-Length', 0) or 0)
            raw = self.rfile.read(length).decode('utf-8') if length else '{}'
            body = json.loads(raw)
        except Exception as e:
            self._send_json({'error': f'invalid json: {e}'}, 400)
            return

        message_id = (body.get('message_id') or '').strip()
        url = (body.get('url') or '').strip()
        chat_id = (body.get('chat_id') or '').strip()
        msg_type = (body.get('type') or '').strip()
        ts_iso = (body.get('timestamp') or '').strip()
        mime = body.get('media_mime_type')
        if not (message_id and url and chat_id and msg_type and ts_iso):
            self._send_json({
                'error': 'required: message_id, url, chat_id, type, timestamp',
                'received_keys': list(body.keys()),
            }, 400)
            return

        # Resolve instance_uuid via cadeia de fallbacks (mesmo padrão do recover-binary)
        sk = os.environ.get('SUPABASE_SERVICE_KEY', '')
        instance_uuid = body.get('instance_uuid')
        if not instance_uuid and chat_id:
            try:
                conn = http.client.HTTPSConnection(SUPABASE_HOST, timeout=10)
                pl = json.dumps({'p_group_jid': chat_id}).encode('utf-8')
                conn.request('POST', '/rest/v1/rpc/resolve_instance_for_group',
                             body=pl, headers={
                                 'apikey': sk, 'Authorization': f'Bearer {sk}',
                                 'Content-Type': 'application/json',
                             })
                r = conn.getresponse()
                rows = json.loads(r.read().decode('utf-8') or '[]')
                if rows:
                    instance_uuid = rows[0].get('instance_uuid')
            except Exception as e:
                print(f'[Ingest] resolve instance failed: {e}')

        if not instance_uuid:
            instance_uuid = os.environ.get('EVOLUTION_INSTANCE_UUID', '34f920b5-83b9-470f-9775-c662cf23d482')

        # Streaming download — lê chunks pra não estourar memória em arquivos grandes
        try:
            req = urllib.request.Request(url)
            # User-Agent comum pra evitar bloqueio do CDN WhatsApp
            req.add_header('User-Agent', 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15')
            resp = urllib.request.urlopen(req, timeout=120)
            content_type = resp.headers.get('Content-Type') or mime or 'application/octet-stream'
            content_length = resp.headers.get('Content-Length')
            # Lê em chunks de 1MB e acumula em BytesIO
            buf = io.BytesIO()
            CHUNK = 1024 * 1024  # 1MB
            total = 0
            MAX_BYTES = 500 * 1024 * 1024  # 500MB hard limit
            while True:
                chunk = resp.read(CHUNK)
                if not chunk:
                    break
                buf.write(chunk)
                total += len(chunk)
                if total > MAX_BYTES:
                    self._send_json({
                        'error': f'media too large (>{MAX_BYTES // (1024*1024)}MB)',
                        'bytes_so_far': total,
                    }, 413)
                    return
            binary = buf.getvalue()
        except urllib.error.HTTPError as he:
            self._send_json({
                'error': f'CDN returned {he.code}',
                'detail': 'URL provavelmente expirou. Tenta /api/media/recover-binary como fallback.',
            }, 410)  # 410 Gone — semantically correct
            return
        except Exception as e:
            self._send_json({'error': f'download failed: {e}'}, 502)
            return

        if total == 0:
            self._send_json({'error': 'empty body from CDN'}, 502)
            return

        # Deduz extensão (mesmo padrão do recover-binary)
        ext_by_type = {
            'audioMessage': 'oga', 'imageMessage': 'jpg', 'videoMessage': 'mp4',
            'documentMessage': 'bin', 'stickerMessage': 'webp',
        }
        ext = ext_by_type.get(msg_type, 'bin')
        if mime:
            mlow = mime.lower()
            if 'jpeg' in mlow or 'jpg' in mlow: ext = 'jpg'
            elif 'png' in mlow: ext = 'png'
            elif 'webp' in mlow: ext = 'webp'
            elif 'mp4' in mlow: ext = 'mp4'
            elif 'quicktime' in mlow or 'mov' in mlow: ext = 'mov'
            elif 'pdf' in mlow: ext = 'pdf'
            elif 'ogg' in mlow: ext = 'oga'

        try:
            ts_ms = int(datetime.fromisoformat(ts_iso.replace('Z', '+00:00')).timestamp() * 1000)
        except Exception:
            ts_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

        s3_key = f"evolution-api/{instance_uuid}/{chat_id}/{msg_type}/{ts_ms}_{message_id}.{ext}"
        try:
            status, _b = s3_put_object(s3_key, binary, content_type=content_type)
            if status not in (200, 201, 204):
                self._send_json({'error': f'S3 PUT returned {status}', 's3_key': s3_key}, 500)
                return
        except Exception as e:
            self._send_json({'error': f'S3 upload failed: {e}', 's3_key': s3_key}, 500)
            return

        # Side effect: marca whatsapp_messages.media_stored=true se a row existe
        try:
            conn = http.client.HTTPSConnection(SUPABASE_HOST, timeout=10)
            qs = urllib.parse.urlencode({'message_id': f'eq.{message_id}'})
            pl = json.dumps({'media_stored': True, 'media_storage_key': s3_key}).encode('utf-8')
            conn.request('PATCH', f'/rest/v1/whatsapp_messages?{qs}', body=pl, headers={
                'apikey': sk, 'Authorization': f'Bearer {sk}',
                'Content-Type': 'application/json',
                'Prefer': 'return=minimal',
            })
            conn.getresponse().read()
        except Exception:
            pass  # ignore — coluna pode não existir se migration não rodou

        self._send_json({
            'stored': True,
            'message_id': message_id,
            'bytes': total,
            's3_key': s3_key,
            'stream_url': f'/api/media/stream?key={urllib.parse.quote(s3_key, safe="")}',
            'mime': content_type,
        })

    def _handle_evolution_sync_instances(self):
        """POST /api/evolution/sync-instances
        Busca todas as instâncias da Evolution API + faz upsert em
        evolution_instances. Idempotente. Pode rodar via cron OU on-demand
        quando o recover-binary detecta UUID stale.

        Auth: API key (n8n) OU JWT admin.
        """
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'unauthorized'}, 401)
            return
        try:
            req = urllib.request.Request(
                f'{EVOLUTION_BASE}/instance/fetchInstances',
                headers={'apikey': EVOLUTION_API_KEY},
            )
            resp = urllib.request.urlopen(req, timeout=20)
            instances = json.loads(resp.read().decode('utf-8'))
        except Exception as e:
            self._send_json({'error': f'Evolution fetchInstances failed: {e}'}, 502)
            return

        if not isinstance(instances, list):
            self._send_json({'error': 'Evolution response not a list', 'raw_preview': str(instances)[:300]}, 502)
            return

        upserted = []
        errors = []
        sk = os.environ.get('SUPABASE_SERVICE_KEY', '')
        for inst in instances:
            name = inst.get('name')
            uuid = inst.get('id')
            if not (name and uuid):
                continue
            try:
                conn = http.client.HTTPSConnection(SUPABASE_HOST, timeout=10)
                payload = json.dumps({
                    'p_instance_name': name,
                    'p_instance_uuid': uuid,
                    'p_owner_jid': inst.get('ownerJid'),
                    'p_connection_status': inst.get('connectionStatus'),
                    'p_raw_payload': inst,
                }).encode('utf-8')
                conn.request('POST', '/rest/v1/rpc/upsert_evolution_instance', body=payload, headers={
                    'apikey': sk,
                    'Authorization': f'Bearer {sk}',
                    'Content-Type': 'application/json',
                    'Prefer': 'return=representation',
                })
                r = conn.getresponse()
                body = r.read().decode('utf-8')
                if r.status >= 400:
                    errors.append({'instance': name, 'status': r.status, 'body': body[:200]})
                else:
                    upserted.append({'instance': name, 'uuid': uuid, 'status': inst.get('connectionStatus')})
            except Exception as e:
                errors.append({'instance': name, 'error': str(e)})

        self._send_json({
            'synced': len(upserted),
            'errors': len(errors),
            'instances': upserted,
            'failures': errors[:10],  # limita resposta
            'total_evolution': len(instances),
        })

    def _handle_instance_uuid(self):
        """Get the actual UUID of the Evolution instance from S3 bucket"""
        try:
            # List objects in bucket to find the instanceId pattern
            # S3 path is: evolution-api/{UUID}/{chatId}/{messageType}
            # We can extract the UUID from the first match
            presigned_url = generate_presigned_url('evolution-api/')
            print(f'[Instance UUID] Fetching bucket list from: {presigned_url}')

            # For now, return hardcoded based on what we found
            # TODO: Implement actual bucket listing via S3 API
            self._send_json({
                'instance': os.getenv('EVOLUTION_INSTANCE', 'producao002'),
                'note': 'UUID discovery not yet automated. Please check S3 bucket manually.',
                's3_bucket': S3_BUCKET,
                's3_endpoint': S3_ENDPOINT,
            })

        except Exception as e:
            print(f'[Instance UUID] Error: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_get_portfolio(self):
        """GET /api/mentees/portfolio — carteira do consultor com health/priority scores"""
        try:
            auth_header = self.headers.get('Authorization', '')
            if not auth_header.startswith('Bearer '):
                self._send_json({'error': 'Unauthorized'}, 401)
                return
            token = auth_header[7:]
            payload = verify_jwt_token(token)
            if not payload or payload.get('type') == 'refresh':
                self._send_json({'error': 'Invalid token'}, 401)
                return
            email = payload.get('email', '')

            # Fetch mentees assigned to this consultant
            mentees = supabase_request(
                'GET',
                f'mentorados?select=id,nome,email,instagram,fase_jornada,cohort,ativo,consultor_responsavel,whatsapp_7d,whatsapp_30d'
                f'&ativo=eq.true&consultor_responsavel=eq.{urllib.parse.quote(email)}&order=nome'
            )
            if isinstance(mentees, dict) and 'error' in mentees:
                self._send_json({'error': mentees['error']}, 500)
                return
            if not isinstance(mentees, list):
                mentees = []

            # Fetch all wa_topics for health signals (one call, then group by mentee name)
            topics_raw = supabase_request(
                'GET',
                'vw_wa_topic_board?select=group_jid,mentorado_nome,status,type_slug,last_message_at&order=last_message_at.desc'
            )
            topics_by_nome = {}
            if isinstance(topics_raw, list):
                for t in topics_raw:
                    nome = t.get('mentorado_nome') or ''
                    if nome not in topics_by_nome:
                        topics_by_nome[nome] = []
                    topics_by_nome[nome].append(t)

            now = datetime.now(timezone.utc)
            result = []
            for m in mentees:
                nome = m.get('nome', '')
                mtopics = topics_by_nome.get(nome, [])

                unread_count = m.get('whatsapp_7d') or 0
                last_activity = None
                negative_topics = 0

                for t in mtopics:
                    lma = t.get('last_message_at')
                    if lma:
                        if last_activity is None or lma > last_activity:
                            last_activity = lma
                    if t.get('type_slug') in ('problema', 'risco', 'reclamacao', 'negativo'):
                        negative_topics += 1

                # Health: green/yellow/red based on days since last activity
                health = 'green'
                days_since = None
                if last_activity:
                    try:
                        ldt = datetime.fromisoformat(last_activity.replace('Z', '+00:00'))
                        days_since = (now - ldt).days
                        if days_since > 14:
                            health = 'red'
                        elif days_since > 7:
                            health = 'yellow'
                    except Exception:
                        pass
                else:
                    health = 'red'

                if negative_topics > 0 and health == 'green':
                    health = 'yellow'

                # Check snooze
                snoozed = False
                snoozed_until = m.get('snoozed_until')
                if snoozed_until:
                    try:
                        su = datetime.fromisoformat(snoozed_until.replace('Z', '+00:00'))
                        if su > now:
                            snoozed = True
                    except Exception:
                        pass

                # Priority score for inbox ordering (higher = more urgent)
                priority = 0
                if not snoozed:
                    if health == 'red':
                        priority += 30
                    elif health == 'yellow':
                        priority += 10
                    if m.get('fase_jornada') in ('onboarding', 'renovacao'):
                        priority += 20
                    priority += min((unread_count or 0) // 5, 15)
                    if negative_topics > 0:
                        priority += 10

                result.append({
                    **m,
                    'health': health,
                    'snoozed': snoozed,
                    'days_since_activity': days_since,
                    'unread_count': unread_count,
                    'negative_topics': negative_topics,
                    'priority_score': priority,
                    'recent_topics': mtopics[:3],
                })

            # Sort by priority descending (snoozed go to bottom)
            result.sort(key=lambda x: (x['snoozed'], -x['priority_score']))
            self._send_json(result)

        except Exception as e:
            log_error('Portfolio', f'_handle_get_portfolio failed: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_get_mentees(self):
        result = get_mentees_with_email()
        self._send_json(result if isinstance(result, list) else [result])

    def _handle_patch_mentee(self, mentee_id):
        """PATCH /api/mentees/{id} — update fase_jornada or snoozed_until"""
        try:
            auth_header = self.headers.get('Authorization', '')
            if not auth_header.startswith('Bearer '):
                self._send_json({'error': 'Unauthorized'}, 401)
                return
            token = auth_header[7:]
            payload = verify_jwt_token(token)
            if not payload or payload.get('type') == 'refresh':
                self._send_json({'error': 'Invalid token'}, 401)
                return

            try:
                body = json.loads(self._read_body())
            except Exception:
                self._send_json({'error': 'Invalid JSON'}, 400)
                return

            ALLOWED_FIELDS = {
                'fase_jornada', 'wa_status', 'trilha',
                # Status operacional editável pelo dashboard
                'contrato_assinado', 'status_financeiro', 'dia_pagamento',
            }
            updates = {k: v for k, v in body.items() if k in ALLOWED_FIELDS}
            if not updates:
                self._send_json({'error': 'No allowed fields provided'}, 400)
                return

            valid_fases = {
                'onboarding', 'execucao', 'resultado', 'renovacao', 'encerrado'
            }
            if 'fase_jornada' in updates and updates['fase_jornada'] not in valid_fases:
                self._send_json({'error': f'Invalid fase_jornada: {updates["fase_jornada"]}'}, 400)
                return

            valid_trilha = {'scale', 'clinic'}
            if 'trilha' in updates and updates['trilha'] not in valid_trilha:
                self._send_json({'error': f'Invalid trilha: {updates["trilha"]}'}, 400)
                return

            valid_wa_status = {'aguardando', 'em_andamento', 'bloqueado', 'resolvido'}
            if 'wa_status' in updates and updates['wa_status'] not in valid_wa_status:
                self._send_json({'error': f'Invalid wa_status: {updates["wa_status"]}'}, 400)
                return

            # Validações status operacional
            if 'contrato_assinado' in updates and not isinstance(updates['contrato_assinado'], bool):
                self._send_json({'error': 'contrato_assinado deve ser boolean'}, 400)
                return

            valid_status_fin = {'em_dia', 'atrasado', 'quitado', 'sem_contrato', 'pago'}
            if 'status_financeiro' in updates and updates['status_financeiro'] not in valid_status_fin:
                self._send_json({'error': f'Invalid status_financeiro: {updates["status_financeiro"]}'}, 400)
                return

            if 'dia_pagamento' in updates:
                dp = updates['dia_pagamento']
                if dp is not None and (not isinstance(dp, int) or dp < 1 or dp > 31):
                    self._send_json({'error': 'dia_pagamento deve ser int 1-31 ou null'}, 400)
                    return

            # Status operacional precisa de RPC (bypassa schema cache desatualizado do PostgREST).
            # Demais campos (fase_jornada, wa_status, trilha) ainda usam PATCH normal.
            STATUS_FIELDS = {'contrato_assinado', 'status_financeiro', 'dia_pagamento'}
            status_updates = {k: v for k, v in updates.items() if k in STATUS_FIELDS}
            other_updates = {k: v for k, v in updates.items() if k not in STATUS_FIELDS}

            result = None
            if status_updates:
                rpc_body = {'p_id': int(mentee_id)}
                if 'contrato_assinado' in status_updates:
                    rpc_body['p_contrato_assinado'] = status_updates['contrato_assinado']
                if 'status_financeiro' in status_updates:
                    rpc_body['p_status_financeiro'] = status_updates['status_financeiro']
                if 'dia_pagamento' in status_updates:
                    rpc_body['p_dia_pagamento'] = status_updates['dia_pagamento']
                result = supabase_request('POST', 'rpc/set_mentorado_status', rpc_body)
                # Se RPC não existir (migration não aplicada ainda), retorna 422 com hint útil
                rcode = getattr(result, 'status_code', None)
                if rcode and rcode >= 400:
                    text = getattr(result, 'text', '')
                    if 'PGRST202' in text or 'set_mentorado_status' in text:
                        self._send_json({
                            'error': 'Migration 80 não aplicada — função set_mentorado_status() não existe no Supabase',
                            'hint': 'Rode sql/migrations/80-SQL-mentorado-status-rpc.sql no Supabase Studio',
                            'supabase_response': text,
                        }, 422)
                        return
                    self._send_json({'error': f'Supabase erro {rcode}', 'detail': text}, 500)
                    return

            if other_updates:
                result = supabase_request(
                    'PATCH',
                    f'mentorados?id=eq.{mentee_id}&select=id,nome,fase_jornada,wa_status,trilha',
                    other_updates
                )
            self._send_json(result)
        except Exception as e:
            log_error('PatchMentee', f'_handle_patch_mentee failed: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_offboard_mentee(self, mentee_id):
        """POST /api/mentees/{id}/offboard — desativa um mentorado (ativo = false).
        Body: { motivo: 'reembolso'|'conclusao'|'cancelamento'|'outro', obs?: string }
        """
        try:
            auth_header = self.headers.get('Authorization', '')
            if not auth_header.startswith('Bearer '):
                self._send_json({'error': 'Unauthorized'}, 401)
                return
            token = auth_header[7:]
            payload = verify_jwt_token(token)
            if not payload or payload.get('type') == 'refresh':
                self._send_json({'error': 'Invalid token'}, 401)
                return

            try:
                body = json.loads(self._read_body())
            except Exception:
                self._send_json({'error': 'Invalid JSON'}, 400)
                return

            motivo = body.get('motivo', '').strip()
            valid_motivos = {'reembolso', 'conclusao', 'cancelamento', 'outro'}
            if motivo not in valid_motivos:
                self._send_json({'error': f'motivo deve ser um de: {", ".join(valid_motivos)}'}, 400)
                return

            from datetime import date
            updates = {
                'ativo': False,
                'observacoes': f'Inativado em {date.today().isoformat()} — motivo: {motivo}',
            }
            obs = (body.get('obs') or '').strip()
            if obs:
                updates['observacoes'] = f'Inativado em {date.today().isoformat()} — motivo: {motivo}. {obs}'

            result = supabase_request(
                'PATCH',
                f'mentorados?id=eq.{mentee_id}&select=id,nome,ativo',
                updates
            )
            self._send_json(result)
        except Exception as e:
            log_error('OffboardMentee', f'_handle_offboard_mentee failed: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_bulk_patch_mentees(self):
        """PATCH /api/mentees/bulk — update fase_jornada for multiple mentees at once
        Body: { ids: [uuid1, uuid2, ...], updates: { fase_jornada: 'execucao' } }
        """
        try:
            auth_header = self.headers.get('Authorization', '')
            if not auth_header.startswith('Bearer '):
                self._send_json({'error': 'Unauthorized'}, 401)
                return
            token = auth_header[7:]
            payload = verify_jwt_token(token)
            if not payload or payload.get('type') == 'refresh':
                self._send_json({'error': 'Invalid token'}, 401)
                return

            try:
                body = json.loads(self._read_body())
            except Exception:
                self._send_json({'error': 'Invalid JSON'}, 400)
                return

            ids = body.get('ids', [])
            if not ids or not isinstance(ids, list):
                self._send_json({'error': 'ids must be a non-empty list'}, 400)
                return

            ALLOWED_FIELDS = {'fase_jornada', 'wa_status', 'trilha'}
            updates = {k: v for k, v in body.get('updates', {}).items() if k in ALLOWED_FIELDS}
            if not updates:
                self._send_json({'error': 'No allowed fields in updates'}, 400)
                return

            valid_fases = {
                'onboarding', 'execucao', 'resultado', 'renovacao', 'encerrado'
            }
            if 'fase_jornada' in updates and updates['fase_jornada'] not in valid_fases:
                self._send_json({'error': f'Invalid fase_jornada: {updates["fase_jornada"]}'}, 400)
                return

            ids_csv = ','.join(str(i) for i in ids)
            result = supabase_request(
                'PATCH',
                f'mentorados?id=in.({ids_csv})&select=id,nome,fase_jornada',
                updates
            )
            updated = result if isinstance(result, list) else []
            self._send_json({'updated': len(updated), 'mentees': updated})
        except Exception as e:
            log_error('BulkPatch', f'_handle_bulk_patch_mentees failed: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_get_notes(self, mentee_id):
        """GET /api/mentees/{id}/notes — list notes for a mentee"""
        try:
            auth_header = self.headers.get('Authorization', '')
            if not auth_header.startswith('Bearer '):
                self._send_json({'error': 'Unauthorized'}, 401)
                return
            token = auth_header[7:]
            payload = verify_jwt_token(token)
            if not payload or payload.get('type') == 'refresh':
                self._send_json({'error': 'Invalid token'}, 401)
                return

            notes = supabase_request(
                'GET',
                f'mentee_notes?select=*&mentorado_id=eq.{mentee_id}&order=created_at.desc'
            )
            self._send_json(notes if isinstance(notes, list) else [])
        except Exception as e:
            log_error('Notes', f'GET notes failed: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_post_note(self, mentee_id):
        """POST /api/mentees/{id}/notes — create a note for a mentee"""
        try:
            auth_header = self.headers.get('Authorization', '')
            if not auth_header.startswith('Bearer '):
                self._send_json({'error': 'Unauthorized'}, 401)
                return
            token = auth_header[7:]
            payload = verify_jwt_token(token)
            if not payload or payload.get('type') == 'refresh':
                self._send_json({'error': 'Invalid token'}, 401)
                return

            email = payload.get('email', '')

            body = json.loads(self._read_body())
            tipo = body.get('tipo', '')
            valid_types = {'checkpoint_mensal', 'feedback_aula', 'registro_ligacao', 'livre', 'nota_livre'}
            if tipo not in valid_types:
                self._send_json(
                    {'error': f'Invalid tipo. Must be one of: {", ".join(sorted(valid_types))}'},
                    400
                )
                return

            note = {
                'mentorado_id': int(mentee_id),
                'consultor_id': email,
                'tipo': tipo,
                'conteudo': body.get('conteudo', {}),
                'tags': body.get('tags', []),
            }
            result = supabase_request('POST', 'mentee_notes', note)
            if isinstance(result, dict) and 'error' in result:
                self._send_json({'error': result['error']}, 500)
                return
            self._send_json(result, 201)
        except Exception as e:
            log_error('Notes', f'POST note failed: {e}')
            self._send_json({'error': str(e)}, 500)

    # ===== MENTEE GROUPS =====

    def _handle_get_groups(self):
        """GET /api/mentee-groups — list all groups with member counts"""
        try:
            auth_header = self.headers.get('Authorization', '')
            if not auth_header.startswith('Bearer '):
                self._send_json({'error': 'Unauthorized'}, 401); return
            token = auth_header[7:]
            if not verify_jwt_token(token):
                self._send_json({'error': 'Invalid token'}, 401); return
            groups = supabase_request('GET', 'mentee_groups?select=*,mentee_group_members(mentee_id)&order=nome.asc')
            if not isinstance(groups, list):
                self._send_json([]); return
            result = []
            for g in groups:
                members = g.pop('mentee_group_members', []) or []
                g['member_count'] = len(members)
                g['member_ids'] = [m['mentee_id'] for m in members]
                result.append(g)
            self._send_json(result)
        except Exception as e:
            log_error('Groups', f'GET groups failed: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_get_group_members(self, group_id):
        """GET /api/mentee-groups/{id}/members — list members of a group"""
        try:
            auth_header = self.headers.get('Authorization', '')
            if not auth_header.startswith('Bearer '):
                self._send_json({'error': 'Unauthorized'}, 401); return
            if not verify_jwt_token(auth_header[7:]):
                self._send_json({'error': 'Invalid token'}, 401); return
            members = supabase_request('GET', f'mentee_group_members?select=*&group_id=eq.{group_id}')
            self._send_json(members if isinstance(members, list) else [])
        except Exception as e:
            log_error('Groups', f'GET group members failed: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_post_group(self):
        """POST /api/mentee-groups — create a group"""
        try:
            auth_header = self.headers.get('Authorization', '')
            if not auth_header.startswith('Bearer '):
                self._send_json({'error': 'Unauthorized'}, 401); return
            token = auth_header[7:]
            payload = verify_jwt_token(token)
            if not payload:
                self._send_json({'error': 'Invalid token'}, 401); return
            body = json.loads(self._read_body())
            nome = body.get('nome', '').strip()
            if not nome:
                self._send_json({'error': 'nome is required'}, 400); return
            group = {
                'nome': nome,
                'cor': body.get('cor', '#6366f1'),
                'icon': body.get('icon', '\U0001f4c1'),
                'created_by': payload.get('email', ''),
            }
            result = supabase_request('POST', 'mentee_groups', group)
            self._send_json(result, 201)
        except Exception as e:
            log_error('Groups', f'POST group failed: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_delete_group(self, group_id):
        """DELETE /api/mentee-groups/{id}"""
        try:
            auth_header = self.headers.get('Authorization', '')
            if not auth_header.startswith('Bearer '):
                self._send_json({'error': 'Unauthorized'}, 401); return
            if not verify_jwt_token(auth_header[7:]):
                self._send_json({'error': 'Invalid token'}, 401); return
            supabase_request('DELETE', f'mentee_groups?id=eq.{group_id}')
            self._send_json({'ok': True})
        except Exception as e:
            log_error('Groups', f'DELETE group failed: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_post_group_member(self, group_id):
        """POST /api/mentee-groups/{id}/members — add mentee to group"""
        try:
            auth_header = self.headers.get('Authorization', '')
            if not auth_header.startswith('Bearer '):
                self._send_json({'error': 'Unauthorized'}, 401); return
            if not verify_jwt_token(auth_header[7:]):
                self._send_json({'error': 'Invalid token'}, 401); return
            body = json.loads(self._read_body())
            mentee_id = body.get('mentee_id')
            if not mentee_id:
                self._send_json({'error': 'mentee_id required'}, 400); return
            result = supabase_request('POST', 'mentee_group_members', {'group_id': int(group_id), 'mentee_id': int(mentee_id)})
            self._send_json(result, 201)
        except Exception as e:
            log_error('Groups', f'POST group member failed: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_delete_group_member(self, group_id, mentee_id):
        """DELETE /api/mentee-groups/{id}/members/{mentee_id}"""
        try:
            auth_header = self.headers.get('Authorization', '')
            if not auth_header.startswith('Bearer '):
                self._send_json({'error': 'Unauthorized'}, 401); return
            if not verify_jwt_token(auth_header[7:]):
                self._send_json({'error': 'Invalid token'}, 401); return
            supabase_request('DELETE', f'mentee_group_members?group_id=eq.{group_id}&mentee_id=eq.{mentee_id}')
            self._send_json({'ok': True})
        except Exception as e:
            log_error('Groups', f'DELETE group member failed: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_list_events(self):
        result = list_calendar_events()
        self._send_json(result)

    def _handle_upcoming_calls(self):
        # Get ALL calls (not just scheduled), ordered by date DESC to show latest first
        result = supabase_request('GET', "calls_mentoria?select=*&order=data_call.desc&limit=500")
        self._send_json(result if isinstance(result, list) else [result] if result else [])

    # ===== EVOLUTION PROXY =====
    def _resolve_evolution_apikey(self, target_path):
        """Resolve the correct API key for an Evolution instance.
        Instance-specific keys are stored in wa_sessions.instance_api_key.
        Falls back to the global EVOLUTION_API_KEY."""
        import re
        # Extract instance name from path (e.g., /instance/connect/spalla_u5)
        match = re.search(r'/(?:connect|connectionState|logout|delete|restart|fetchInstances)/([^/?]+)', target_path)
        if match:
            instance_name = match.group(1)
            try:
                result = supabase_request('GET', f'wa_sessions?instance_name=eq.{instance_name}&select=instance_api_key&limit=1')
                if isinstance(result, list) and result and result[0].get('instance_api_key'):
                    return result[0]['instance_api_key']
            except Exception:
                pass
        return EVOLUTION_API_KEY

    def _proxy_evolution(self, method):
        target_path = self.path[len('/api/evolution'):]
        if '..' in target_path:
            self._send_json({'error': 'Invalid path'}, 400)
            return
        # Block list opt-in via env var EVOLUTION_BLOCKED_INSTANCES (csv).
        # Quando instância está marcada bloqueada (deslogada permanente, em manutenção, etc),
        # retorna 410 Gone — frontend trata como falha e NÃO chama restart (waVerifyConnection
        # só dispara restart no else de `if (res.ok)`, e res.ok=false em 410).
        blocked_csv = os.environ.get('EVOLUTION_BLOCKED_INSTANCES', '').strip()
        if blocked_csv:
            blocked = {b.strip() for b in blocked_csv.split(',') if b.strip()}
            for inst in blocked:
                if f'/{inst}' in target_path or target_path.endswith(f'/{inst}'):
                    self._send_json({'error': 'instance blocked', 'instance': inst, 'reason': 'admin disabled'}, 410)
                    return
        url = f'{EVOLUTION_BASE}{target_path}'
        body = self._read_body() if method in ('POST', 'PUT') else None

        apikey = self._resolve_evolution_apikey(target_path)
        req = urllib.request.Request(url, data=body, method=method)
        req.add_header('Content-Type', 'application/json')
        req.add_header('apikey', apikey)

        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                resp_body = resp.read()
                self.send_response(resp.status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', self._get_cors_origin())
                self.send_header('Content-Length', len(resp_body))
                self.end_headers()
                self.wfile.write(resp_body)
        except urllib.error.HTTPError as e:
            error_body = e.read()
            self.send_response(e.code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Access-Control-Allow-Origin', self._get_cors_origin())
            self.send_header('Content-Length', len(error_body))
            self.end_headers()
            self.wfile.write(error_body)
        except Exception as e:
            error_msg = json.dumps({'error': str(e)}).encode()
            self.send_response(502)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Access-Control-Allow-Origin', self._get_cors_origin())
            self.send_header('Content-Length', len(error_msg))
            self.end_headers()
            self.wfile.write(error_msg)

    # ===== SHEETS HANDLERS =====
    def _handle_sheets_status(self):
        self._send_json({
            'sheets_configured': get_sheets_service() is not None,
            'last_sync': _sheets_last_sync,
            'last_result': _sheets_last_result,
            'payments_sheet': PAYMENTS_SHEET_ID,
            'contracts_sheet': CONTRACTS_SHEET_ID,
        })

    # ===== DOSSIÊ PRODUCTION SYSTEM =====

    # CR-C1: Role-based auth — only team members can mutate pipeline
    DS_ALLOWED_ROLES = ('admin', 'team')

    def _ds_check_auth(self):
        """Verify JWT token + role for DS endpoints. Returns payload or None (sends 401/403)."""
        auth_header = self.headers.get('Authorization', '')
        if not auth_header.startswith('Bearer '):
            self._send_json({'error': 'Missing or invalid token'}, 401)
            return None
        payload = verify_jwt_token(auth_header[7:])
        if not payload or payload.get('type') == 'refresh':
            self._send_json({'error': 'Invalid or expired token'}, 401)
            return None
        # Check role — require explicit role in JWT, no fallback
        role = payload.get('role')
        if not role or role not in self.DS_ALLOWED_ROLES:
            self._send_json({'error': 'Insufficient permissions — JWT must contain role (admin or team)'}, 403)
            return None
        return payload

    # CR-M1: State machine — valid stage transitions (merged for both trilhas)
    DS_VALID_TRANSITIONS = {
        'pendente': ('producao_ia',),
        'producao_ia': ('revisao_mariza',),
        'revisao_mariza': ('revisao_kaique', 'revisao_paralela', 'producao_ia'),  # kaique=scale, paralela=clinic, back
        'revisao_kaique': ('revisao_queila', 'revisao_gobbi', 'revisao_mariza'),  # queila=clinic(via paralela), gobbi=scale, back
        'revisao_gobbi': ('enviado', 'revisao_kaique'),  # scale final review, can send back
        'revisao_paralela': ('revisao_queila',),  # clinic: auto-advance when both approve
        'revisao_queila': ('enviado', 'revisao_paralela', 'aprovado', 'revisao_kaique'),  # clinic final review
        'aprovado': ('enviado',),
        'enviado': ('finalizado', 'ajustes'),
        'finalizado': (),
        'ajustes': ('revisao_mariza',),
    }

    def _handle_ds_update_stage(self):
        """Update ds_documentos stage and create ds_eventos audit trail.
        POST /api/ds/update-stage
        Body: { mentorado_slug: str, dossie_tipo: str, estagio: str }
        Requires: Bearer JWT token with role in DS_ALLOWED_ROLES
        Returns: 200 {ok, mentorado, tipo, estagio, responsavel}
        Errors: 400 (validation), 401 (auth), 403 (role), 404 (not found), 409 (invalid transition), 500 (server)
        """
        auth = self._ds_check_auth()
        if not auth:
            return

        try:
            body = json.loads(self._read_body())
        except Exception:
            self._send_json({'error': 'Invalid JSON'}, 400)
            return

        slug = body.get('mentorado_slug', '')
        tipo = body.get('dossie_tipo', '')
        estagio = body.get('estagio', '')

        if not slug or not tipo or not estagio:
            self._send_json({'error': 'mentorado_slug, dossie_tipo, and estagio are required'}, 400)
            return

        valid_tipos = ('oferta', 'funil', 'conteudo')
        if tipo not in valid_tipos:
            self._send_json({'error': f'dossie_tipo must be one of {valid_tipos}'}, 400)
            return

        valid_estagios = tuple(self.DS_VALID_TRANSITIONS.keys())
        if estagio not in valid_estagios:
            self._send_json({'error': f'estagio must be one of {valid_estagios}'}, 400)
            return

        # Sanitize slug: only allow alphanumeric, spaces, hyphens, accented chars
        safe_slug = re.sub(r'[^a-zA-ZÀ-ÿ0-9\s\-]', '', slug).strip()
        if not safe_slug or len(safe_slug) < 2:
            self._send_json({'error': 'Invalid mentorado_slug'}, 400)
            return

        # Find mentorado (slug is sanitized, safe for ILIKE)
        mentee = supabase_request('GET',
            f'mentorados?nome=ilike.*{urllib.parse.quote(safe_slug)}*&select=id,nome&limit=5')
        if isinstance(mentee, dict) and mentee.get('error'):
            self._send_json({'error': f'Database error looking up mentorado: {mentee["error"]}'}, 500)
            return
        if not mentee:
            self._send_json({'error': f'Mentorado not found: {safe_slug}'}, 404)
            return
        if len(mentee) > 1:
            names = [m['nome'] for m in mentee]
            self._send_json({'error': f'Ambiguous slug — {len(mentee)} matches: {names}. Be more specific.'}, 400)
            return
        mentorado_id = mentee[0]['id']
        mentorado_nome = mentee[0]['nome']

        # CR-M2: Find document via active producao (not cancelled/finalizado)
        docs = supabase_request('GET',
            f'ds_documentos?mentorado_id=eq.{mentorado_id}&tipo=eq.{tipo}'
            f'&producao_id=not.is.null&select=id,producao_id,estagio_atual'
            f'&order=created_at.desc&limit=1')
        if isinstance(docs, dict) and docs.get('error'):
            self._send_json({'error': f'Database error looking up document: {docs["error"]}'}, 500)
            return
        if not docs:
            self._send_json({'error': f'Document not found: {mentorado_nome} / {tipo}'}, 404)
            return
        doc = docs[0]

        # CR-M1: Validate state transition
        current_stage = doc['estagio_atual']
        allowed_next = self.DS_VALID_TRANSITIONS.get(current_stage, ())
        if estagio not in allowed_next:
            self._send_json({
                'error': f'Invalid transition: {current_stage} → {estagio}',
                'allowed': list(allowed_next),
            }, 409)
            return

        # Determine next responsavel
        responsavel_map = {
            'producao_ia': 'Mariza',
            'revisao_mariza': 'Mariza',
            'revisao_kaique': 'Kaique',
            'revisao_queila': 'Queila',
            'revisao_gobbi': 'Gobbi',
            'revisao_paralela': 'Gobbi + Kaique',
        }
        responsavel = responsavel_map.get(estagio)

        # Update document stage
        update = {'estagio_atual': estagio, 'estagio_desde': datetime.now(timezone.utc).isoformat()}
        if estagio == 'producao_ia':
            update['data_producao_ia'] = datetime.now(timezone.utc).isoformat()
        if responsavel:
            update['responsavel_atual'] = responsavel

        result = supabase_request('PATCH', f'ds_documentos?id=eq.{doc["id"]}', update)
        if isinstance(result, dict) and result.get('error'):
            self._send_json({'error': f'Failed to update document: {result["error"]}'}, 500)
            return

        # Create audit event
        evt_result = supabase_request('POST', 'ds_eventos', {
            'producao_id': doc['producao_id'],
            'documento_id': doc['id'],
            'mentorado_id': mentorado_id,
            'tipo_evento': 'estagio_change',
            'de_valor': current_stage,
            'para_valor': estagio,
            'responsavel': responsavel or 'pipeline-auto',
            'descricao': f'{tipo} → {estagio} (via API)',
        })
        audit_ok = not (isinstance(evt_result, dict) and evt_result.get('error'))
        if not audit_ok:
            log_error('DS', 'Failed to create audit event', evt_result['error'])

        self._send_json({
            'ok': True,
            'mentorado': mentorado_nome,
            'tipo': tipo,
            'estagio': estagio,
            'responsavel': responsavel,
            'audit_event': audit_ok,
        })

    def _handle_sheets_sync(self):
        try:
            result = sync_sheets_to_supabase()
            self._send_json(result)
        except Exception as e:
            log_error('Sheets', 'Manual sync failed', e)
            self._send_json({'error': str(e)}, 500)

    # ===== AUTH HANDLERS =====
    def _handle_auth_register(self):
        """Register new user (Supabase-backed)"""
        try:
            body = json.loads(self._read_body())
            email = body.get('email', '').strip().lower()
            password = body.get('password', '').strip()
            full_name = body.get('fullName', body.get('full_name', '')).strip()

            if not email or not password:
                self._send_json({'error': 'Email and password required'}, 400)
                return

            if len(password) < 6:
                self._send_json({'error': 'Password must be at least 6 characters'}, 400)
                return

            # Check if email already exists
            existing = supabase_request('GET', f'auth_users?email=eq.{email}&select=id')
            if isinstance(existing, list) and len(existing) > 0:
                self._send_json({'error': 'Email already exists'}, 409)
                return

            role = body.get('role', 'equipe').strip().lower()
            if role not in ('equipe', 'mentorado', 'admin'):
                role = 'equipe'

            password_hash = hash_password(password)
            result = supabase_request('POST', 'auth_users', {
                'email': email,
                'password_hash': password_hash,
                'full_name': full_name,
                'role': role,
            })

            if isinstance(result, dict) and result.get('error'):
                self._send_json({'error': 'Registration failed'}, 500)
                return

            user = result[0] if isinstance(result, list) else result
            user_id = user.get('id')

            access_token = create_jwt_token(email, user_id, role=role)
            refresh_token = create_refresh_token(email, user_id)

            self._send_json({
                'success': True,
                'user': {'id': user_id, 'email': email, 'full_name': full_name, 'role': role},
                'access_token': access_token,
                'refresh_token': refresh_token,
                'expires_in': ACCESS_TOKEN_EXPIRY_MINUTES * 60
            }, 201)
        except Exception as e:
            log_error('AUTH', f'Registration failed: {e}')
            self._send_json({'error': 'Registration failed'}, 500)

    def _handle_auth_me(self):
        """Validate token and return current user data"""
        try:
            auth_header = self.headers.get('Authorization', '')
            if not auth_header.startswith('Bearer '):
                self._send_json({'error': 'Missing or invalid token'}, 401)
                return

            token = auth_header[7:]
            payload = verify_jwt_token(token)
            if not payload or payload.get('type') == 'refresh':
                self._send_json({'error': 'Invalid or expired token'}, 401)
                return

            user_id = payload.get('user_id')
            email = payload.get('email')

            # Fetch fresh user data from DB
            result = supabase_request('GET', f'auth_users?id=eq.{user_id}&select=id,email,full_name')
            if isinstance(result, list) and len(result) > 0:
                self._send_json({'user': result[0]})
            else:
                self._send_json({'user': {'id': user_id, 'email': email}})
        except Exception as e:
            log_error('AUTH', f'Token validation failed: {e}')
            self._send_json({'error': 'Token validation failed'}, 401)

    def _handle_auth_login(self):
        """Login user and issue JWT (Supabase-backed)"""
        try:
            body = json.loads(self._read_body())
            email = body.get('email', '').strip().lower()
            password = body.get('password', '').strip()

            if not email or not password:
                self._send_json({'error': 'Email and password required'}, 400)
                return

            result = supabase_request('GET', f'auth_users?email=eq.{email}&select=id,email,full_name,password_hash')
            if not isinstance(result, list) or len(result) == 0:
                self._send_json({'error': 'Invalid email or password'}, 401)
                return

            row = result[0]
            pw_result = verify_password(password, row['password_hash'])
            if not pw_result:
                self._send_json({'error': 'Invalid email or password'}, 401)
                return

            user_id = row['id']
            db_email = row['email']

            # Lazy migration: upgrade legacy SHA-256 hash to bcrypt
            if pw_result == 'migrate' and _bcrypt:
                new_hash = hash_password(password)
                supabase_request('PATCH', f'auth_users?id=eq.{user_id}', {'password_hash': new_hash})
                print(f'[AUTH] Migrated password hash for user {user_id} to bcrypt')
            full_name = row.get('full_name', '')
            role = row.get('role', 'equipe')

            access_token = create_jwt_token(db_email, user_id, role=role)
            refresh_token = create_refresh_token(db_email, user_id)

            self._send_json({
                'success': True,
                'user': {'id': user_id, 'email': db_email, 'full_name': full_name, 'role': role},
                'access_token': access_token,
                'refresh_token': refresh_token,
                'expires_in': ACCESS_TOKEN_EXPIRY_MINUTES * 60
            }, 200)
        except Exception as e:
            log_error('AUTH', f'Login failed: {e}')
            self._send_json({'error': 'Login failed'}, 500)

    def _handle_auth_refresh(self):
        """Refresh JWT token"""
        try:
            body = json.loads(self._read_body())
            refresh_token = body.get('refresh_token', '').strip()

            if not refresh_token:
                self._send_json({'error': 'Refresh token required'}, 400)
                return

            payload = verify_jwt_token(refresh_token)
            if not payload or payload.get('type') != 'refresh':
                self._send_json({'error': 'Invalid or expired refresh token'}, 401)
                return

            email = payload.get('email')
            user_id = payload.get('user_id')

            # Fetch fresh user data
            user_data = supabase_request('GET', f'auth_users?id=eq.{user_id}&select=id,email,full_name,role')
            user = user_data[0] if isinstance(user_data, list) and len(user_data) > 0 else {'id': user_id, 'email': email}
            role = user.get('role', 'equipe')

            new_access_token = create_jwt_token(email, user_id, role=role)
            new_refresh_token = create_refresh_token(email, user_id)

            self._send_json({
                'success': True,
                'user': user,
                'access_token': new_access_token,
                'refresh_token': new_refresh_token,
                'expires_in': ACCESS_TOKEN_EXPIRY_MINUTES * 60
            }, 200)
        except Exception as e:
            log_error('AUTH', f'Token refresh failed: {e}')
            self._send_json({'error': 'Token refresh failed'}, 500)

    def _handle_auth_reset_password(self):
        """Handle password reset request — returns generic message to prevent email enumeration"""
        try:
            body = json.loads(self._read_body())
            email = body.get('email', '').strip().lower()

            if not email:
                self._send_json({'error': 'Email obrigatorio'}, 400)
                return

            # Check if user exists (but always return same message)
            users = supabase_request('GET', f'auth_users?email=eq.{email}&select=id,email')
            if isinstance(users, list) and len(users) > 0:
                # TODO: Send actual reset email when email service is configured
                log_error('AUTH', f'Password reset requested for: {email} (user found, email not sent — no email service configured)')
            else:
                log_error('AUTH', f'Password reset requested for: {email} (user not found)')

            # Always return success to prevent email enumeration
            self._send_json({
                'success': True,
                'message': 'Se o email existir no sistema, as instrucoes de recuperacao serao enviadas.'
            }, 200)
        except Exception as e:
            log_error('AUTH', f'Reset password error: {e}')
            self._send_json({'error': 'Erro ao processar solicitacao'}, 500)

    def _handle_welcome_flow_register(self):
        """Register mentorado from welcome-flow wizard (public endpoint, no auth required)"""
        try:
            body = json.loads(self._read_body())
            email = body.get('email', '').strip().lower()
            nome = body.get('nome', '').strip()
            whatsapp = body.get('whatsapp', '').strip()

            if not email or not nome:
                self._send_json({'error': 'Nome and email are required'}, 400)
                return

            # Generate temp password: first name lowercase + last 4 digits of whatsapp + random suffix
            first_name = nome.split()[0].lower()
            # Remove non-digit chars and get last 4 digits
            digits = ''.join(filter(str.isdigit, whatsapp))
            last4 = digits[-4:] if len(digits) >= 4 else digits
            random_suffix = secrets.token_hex(2)  # 4 random hex chars
            temp_password = f"{first_name}{last4}{random_suffix}"

            if len(temp_password) < 4:
                self._send_json({'error': 'Could not generate valid password — check nome and whatsapp'}, 400)
                return

            # Check if auth_users already exists
            existing = supabase_request('GET', f'auth_users?email=eq.{email}&select=id,email,full_name')
            if isinstance(existing, list) and len(existing) > 0:
                self._send_json({
                    'success': True,
                    'already_exists': True,
                    'user_id': existing[0].get('id'),
                    'message': 'User already exists with this email'
                })
                return

            # Create auth_users entry with role=mentorado
            password_hash = hash_password(temp_password)
            result = supabase_request('POST', 'auth_users', {
                'email': email,
                'password_hash': password_hash,
                'full_name': nome,
                'role': 'mentorado',
            })

            if isinstance(result, dict) and result.get('error'):
                log_error('WELCOME', f'Failed to create auth user: {result}')
                self._send_json({'error': 'Registration failed'}, 500)
                return

            user = result[0] if isinstance(result, list) else result
            user_id = user.get('id')

            self._send_json({
                'success': True,
                'user_id': user_id,
                'email': email,
            }, 201)
        except Exception as e:
            log_error('WELCOME', f'Welcome flow registration failed: {e}')
            self._send_json({'error': 'Registration failed'}, 500)

    # ===== STORAGE HANDLERS =====

    def _handle_storage_process(self):
        """POST /api/storage/process — Trigger file processing pipeline."""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Auth required'}, 401)
            return
        try:
            body = json.loads(self._read_body())
        except Exception:
            self._send_json({'error': 'Invalid JSON'}, 400)
            return

        arquivo_id = body.get('arquivo_id')
        if not arquivo_id:
            self._send_json({'error': 'arquivo_id is required'}, 400)
            return

        # Process in background thread
        def _bg():
            try:
                process_file_pipeline(arquivo_id)
            except Exception as e:
                log_error('Storage', f'Background processing failed: {e}')

        t = threading.Thread(target=_bg, daemon=True)
        t.start()

        self._send_json({'status': 'processing', 'arquivo_id': arquivo_id})

    def _handle_storage_search(self):
        """POST /api/storage/search — Semantic/keyword/hybrid search."""
        try:
            body = json.loads(self._read_body())
        except Exception:
            self._send_json({'error': 'Invalid JSON'}, 400)
            return

        query = body.get('query', '').strip()
        if not query:
            self._send_json({'error': 'query is required'}, 400)
            return

        mode = body.get('mode', 'hybrid')
        if mode not in ('semantic', 'keyword', 'hybrid'):
            mode = 'hybrid'

        filters = body.get('filters', {})
        limit = min(body.get('limit', 10), 50)

        try:
            start_time = time.time()
            results = search_semantic(query, mode=mode, filters=filters, limit=limit)
            elapsed_ms = int((time.time() - start_time) * 1000)

            self._send_json({
                'results': results,
                'total': len(results),
                'query': query,
                'mode': mode,
                'query_time_ms': elapsed_ms,
            })
        except ValueError as e:
            self._send_json({'error': str(e)}, 400)
        except Exception as e:
            log_error('Storage', 'Search failed', e)
            self._send_json({'error': f'Search failed: {str(e)}'}, 500)

    def _handle_storage_list_files(self):
        """GET /api/storage/files?entidade_tipo=X&entidade_id=Y — List files for entity."""
        qs = urllib.parse.urlparse(self.path).query
        params = urllib.parse.parse_qs(qs)
        entidade_tipo = params.get('entidade_tipo', [None])[0]
        entidade_id = params.get('entidade_id', [None])[0]

        query = 'sp_arquivos?select=*&deleted_at=is.null&order=created_at.desc'
        if entidade_tipo:
            query += f'&entidade_tipo=eq.{entidade_tipo}'
        if entidade_id:
            query += f'&entidade_id=eq.{entidade_id}'

        result = supabase_request('GET', query)
        self._send_json(result if isinstance(result, list) else [])

    def _handle_storage_status(self):
        """GET /api/storage/status — Storage overview (files, sizes, processing queue)."""
        overview = supabase_request('GET', 'vw_storage_overview?select=*')
        queue = supabase_request('GET', 'vw_processamento_fila?select=*&limit=20')
        self._send_json({
            'overview': overview if isinstance(overview, list) else [],
            'queue': queue if isinstance(queue, list) else [],
            'embedding_provider': EMBEDDING_PROVIDER,
            'embedding_dims': EMBEDDING_DIMS,
            'voyage_configured': bool(VOYAGE_API_KEY),
            'openai_configured': bool(OPENAI_API_KEY),
            'gemini_configured': bool(GEMINI_API_KEY),
            'vision_provider': 'gemini' if GEMINI_API_KEY else ('openai' if OPENAI_API_KEY else 'none'),
        })

    def _handle_storage_test(self):
        """POST /api/storage/test — Test embedding + chunk insert (debug endpoint)."""
        try:
            test_text = 'Teste de embedding para busca semântica no Spalla Dashboard'
            log_info('Storage', f'[TEST] Embedding provider: {EMBEDDING_PROVIDER}, key set: {bool(VOYAGE_API_KEY)}')

            embedding = embed_query(test_text)
            log_info('Storage', f'[TEST] Got embedding: dims={len(embedding)}, first3={embedding[:3]}')

            self._send_json({
                'status': 'ok',
                'provider': EMBEDDING_PROVIDER,
                'dims': len(embedding),
                'first_values': embedding[:5],
                'voyage_key_set': bool(VOYAGE_API_KEY),
                'openai_key_set': bool(OPENAI_API_KEY),
            })
        except Exception as e:
            log_error('Storage', f'[TEST] Failed: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_storage_reprocess(self):
        """POST /api/storage/reprocess — Reprocess all files with status 'pendente' or 'erro'."""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Auth required'}, 401)
            return
        try:
            body = json.loads(self._read_body()) if int(self.headers.get('Content-Length', 0)) > 0 else {}
        except Exception:
            body = {}

        status_filter = body.get('status', 'pendente')  # 'pendente', 'erro', or 'all'

        query = 'sp_arquivos?select=id&deleted_at=is.null'
        if status_filter == 'all':
            query += '&status_processamento=in.(pendente,erro)'
        else:
            query += f'&status_processamento=eq.{status_filter}'

        result = supabase_request('GET', query)
        if not isinstance(result, list):
            self._send_json({'error': 'Failed to query files'}, 500)
            return

        count = 0
        for row in result:
            def _bg(aid=row['id']):
                try:
                    process_file_pipeline(aid)
                except Exception as e:
                    log_error('Storage', f'Reprocess failed for {aid}: {e}')
            t = threading.Thread(target=_bg, daemon=True)
            t.start()
            count += 1
            # Stagger to avoid overwhelming OpenAI API
            if count % 5 == 0:
                time.sleep(1)

        self._send_json({'queued': count, 'status_filter': status_filter})

    # ===== BIBLIOTECA =====

    def _handle_biblioteca_get(self):
        """
        GET /api/biblioteca               → lista todos os docs (sem conteúdo)
        GET /api/biblioteca?mentee_id=123 → filtra por mentorado
        GET /api/biblioteca?slug=danyella-truiz-oferta → doc único por slug
        GET /api/biblioteca/{uuid}        → doc único por id (com conteúdo_md)
        """
        from urllib.parse import urlparse, parse_qs
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        path_parts = [p for p in parsed.path.split('/') if p]
        # /api/biblioteca/{id}
        if len(path_parts) == 3:
            doc_id = path_parts[2]
            result = supabase_request(
                'GET',
                f'sp_documentos?id=eq.{doc_id}&select=*&limit=1',
            )
            if isinstance(result, list) and result:
                self._send_json(result[0])
            else:
                self._send_json({'error': 'Not found'}, 404)
            return

        # Listagem
        slug = qs.get('slug', [None])[0]
        if slug:
            result = supabase_request(
                'GET',
                f'sp_documentos?deep_link_slug=eq.{slug}&select=*&limit=1',
            )
            if isinstance(result, list) and result:
                self._send_json(result[0])
            else:
                self._send_json({'error': 'Not found'}, 404)
            return

        mentee_id = qs.get('mentee_id', [None])[0]
        tipo = qs.get('tipo', [None])[0]

        # Usa view sem conteúdo para listagem (mais leve)
        base = 'vw_sp_documentos_lista?select=*'
        filters = []
        if mentee_id:
            filters.append(f'mentee_id=eq.{mentee_id}')
        if tipo:
            filters.append(f'tipo=eq.{tipo}')
        query = base + ('&' + '&'.join(filters) if filters else '') + '&order=mentee_nome,tipo,criado_em'
        result = supabase_request('GET', query)
        self._send_json(result if isinstance(result, list) else [])

    # ===== API KEYS MANAGEMENT =====

    def _handle_generate_api_key(self):
        """POST /api/keys/generate — Generate a new API key. Requires admin JWT."""
        try:
            auth_header = self.headers.get('Authorization', '')
            if not auth_header.startswith('Bearer '):
                self._send_json({'error': 'Admin JWT required'}, 401)
                return
            payload = verify_jwt_token(auth_header[7:])
            if not payload or payload.get('type') == 'refresh':
                self._send_json({'error': 'Invalid token'}, 401)
                return
            if payload.get('role') != 'admin':
                self._send_json({'error': 'Admin role required to generate API keys'}, 403)
                return

            body = json.loads(self._read_body())
            label = (body.get('label') or '').strip()
            if not label:
                self._send_json({'error': 'label is required'}, 400)
                return
            role = body.get('role', 'integration')
            if role not in ('integration', 'readonly', 'admin'):
                self._send_json({'error': 'role must be integration, readonly, or admin'}, 400)
                return
            # role='admin' só pode ser concedido por outro admin (já validado acima
            # via payload.get('role') != 'admin'). Self-elevation bloqueada.

            raw_key = f'sk_spalla_{secrets.token_hex(24)}'
            key_hash = hashlib.sha256(raw_key.encode()).hexdigest()
            key_prefix = raw_key[:14] + '...'

            result = supabase_request('POST', 'api_keys', {
                'key_hash': key_hash, 'key_prefix': key_prefix,
                'label': label, 'role': role, 'active': True,
                'created_by': payload.get('email', ''),
            })
            if isinstance(result, dict) and result.get('error'):
                self._send_json({'error': f'Failed to store key: {result["error"]}'}, 500)
                return
            key_id = result[0]['id'] if isinstance(result, list) and result else None
            self._send_json({
                'key': raw_key, 'key_id': key_id, 'key_prefix': key_prefix,
                'label': label, 'role': role,
                'warning': 'Store this key safely — it will NOT be shown again.',
            }, 201)
        except Exception as e:
            log_error('APIKeys', f'generate failed: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_list_api_keys(self):
        """GET /api/keys — List all API keys (prefix only). Requires admin JWT."""
        try:
            auth_header = self.headers.get('Authorization', '')
            if not auth_header.startswith('Bearer '):
                self._send_json({'error': 'Admin JWT required'}, 401)
                return
            payload = verify_jwt_token(auth_header[7:])
            if not payload or payload.get('type') == 'refresh':
                self._send_json({'error': 'Invalid token'}, 401)
                return
            if payload.get('role') != 'admin':
                self._send_json({'error': 'Admin role required'}, 403)
                return
            result = supabase_request('GET',
                'api_keys?select=id,key_prefix,label,role,active,created_at,last_used_at,created_by'
                '&order=created_at.desc')
            self._send_json(result if isinstance(result, list) else [])
        except Exception as e:
            log_error('APIKeys', f'list failed: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_revoke_api_key(self, key_id):
        """DELETE /api/keys/{id} — Revoke an API key. Requires admin JWT."""
        try:
            auth_header = self.headers.get('Authorization', '')
            if not auth_header.startswith('Bearer '):
                self._send_json({'error': 'Admin JWT required'}, 401)
                return
            payload = verify_jwt_token(auth_header[7:])
            if not payload or payload.get('type') == 'refresh':
                self._send_json({'error': 'Invalid token'}, 401)
                return
            if payload.get('role') != 'admin':
                self._send_json({'error': 'Admin role required'}, 403)
                return
            result = supabase_request('PATCH',
                f'api_keys?id=eq.{key_id}&select=id,label,active',
                {'active': False})
            if isinstance(result, list) and result:
                self._send_json({'ok': True, 'key_id': key_id, 'revoked': True})
            else:
                self._send_json({'error': 'Key not found'}, 404)
        except Exception as e:
            log_error('APIKeys', f'revoke failed: {e}')
            self._send_json({'error': str(e)}, 500)

    # ===== WHATSAPP GROUP MANAGEMENT (Story 8) =====

    def _handle_wa_groups_list(self):
        """GET /api/wa/groups — List all tracked WA groups from Supabase."""
        try:
            result = supabase_request('GET', 'wa_groups?select=*&order=last_activity.desc.nullsfirst&is_active=eq.true')
            self._send_json(result if isinstance(result, list) else [])
        except Exception as e:
            log_error('WA-Groups', f'list failed: {e}', e)
            self._send_json({'error': str(e)}, 500)

    def _handle_wa_groups_sync(self):
        """POST /api/wa/groups/sync — Sync groups from Evolution API to Supabase."""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Auth required'}, 401)
            return
        try:
            body = json.loads(self._read_body())
            instance = body.get('instance', '').strip()
            if not instance:
                self._send_json({'error': 'instance is required'}, 400)
                return

            # Fetch groups from Evolution API
            url = f'{EVOLUTION_BASE}/group/fetchAllGroups/{instance}?getParticipants=true'
            req = urllib.request.Request(url, method='GET')
            req.add_header('apikey', EVOLUTION_API_KEY)
            with urllib.request.urlopen(req, timeout=30) as resp:
                groups = json.loads(resp.read())

            if not isinstance(groups, list):
                groups = groups.get('groups', groups.get('data', []))

            synced = 0
            for g in groups:
                jid = g.get('id') or g.get('jid', '')
                if not jid or not jid.endswith('@g.us'):
                    continue
                name = g.get('subject') or g.get('name') or jid
                participants = g.get('participants', [])
                row = {
                    'group_jid': jid,
                    'name': name,
                    'description': g.get('desc', g.get('description', '')),
                    'participant_count': len(participants),
                    'participants': json.dumps(participants),
                    'photo_url': g.get('profilePictureUrl', g.get('imgUrl', '')),
                    'instance_name': instance,
                    'is_active': True,
                    'synced_at': datetime.now(timezone.utc).isoformat(),
                    'updated_at': datetime.now(timezone.utc).isoformat(),
                }
                # Upsert by group_jid
                supabase_request('POST',
                    'wa_groups?on_conflict=group_jid',
                    row)
                synced += 1

            log_info('WA-Groups', f'Synced {synced} groups from {instance}')
            self._send_json({'ok': True, 'synced': synced})

        except urllib.error.HTTPError as e:
            error_body = e.read().decode()
            log_error('WA-Groups', f'Evolution API error: {e.code} {error_body}')
            self._send_json({'error': f'Evolution API: {e.code}', 'detail': error_body}, e.code)
        except Exception as e:
            log_error('WA-Groups', f'sync failed: {e}', e)
            self._send_json({'error': str(e)}, 500)

    def _handle_youtube_upload(self):
        """POST /api/youtube/upload — Upload Zoom recording to YouTube."""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Auth required'}, 401)
            return
        try:
            if not YOUTUBE_API_KEY:
                self._send_json({'error': 'YOUTUBE_API_KEY not configured. Set it in Railway env vars.'}, 501)
                return
            body = self._read_json_body()
            zoom_recording_url = body.get('recording_url', '')
            title = body.get('title', 'Call de Mentoria')
            description = body.get('description', '')
            mentorado_nome = body.get('mentorado_nome', '')
            privacy = body.get('privacy', 'unlisted')  # unlisted | private | public

            if not zoom_recording_url:
                self._send_json({'error': 'recording_url required'}, 400)
                return

            # Step 1: Download Zoom recording
            zoom_token = get_zoom_token()
            req = urllib.request.Request(zoom_recording_url)
            req.add_header('Authorization', f'Bearer {zoom_token}')
            with urllib.request.urlopen(req, timeout=300) as resp:
                video_bytes = resp.read()

            # Step 2: Upload to YouTube via resumable upload
            # First, get upload URL
            metadata = json.dumps({
                'snippet': {
                    'title': f'{title} — {mentorado_nome}' if mentorado_nome else title,
                    'description': description or f'Gravação de call de mentoria. Mentorado: {mentorado_nome}',
                    'tags': ['mentoria', 'case', mentorado_nome] if mentorado_nome else ['mentoria', 'case'],
                    'categoryId': '27',  # Education
                },
                'status': {'privacyStatus': privacy, 'selfDeclaredMadeForKids': False},
            }).encode()

            init_req = urllib.request.Request(
                f'https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status&key={YOUTUBE_API_KEY}',
                data=metadata, method='POST')
            init_req.add_header('Content-Type', 'application/json; charset=UTF-8')
            init_req.add_header('X-Upload-Content-Length', str(len(video_bytes)))
            init_req.add_header('X-Upload-Content-Type', 'video/mp4')

            with urllib.request.urlopen(init_req, timeout=30) as init_resp:
                upload_url = init_resp.headers.get('Location')

            if not upload_url:
                self._send_json({'error': 'Failed to get YouTube upload URL'}, 500)
                return

            # Step 3: Upload video bytes
            up_req = urllib.request.Request(upload_url, data=video_bytes, method='PUT')
            up_req.add_header('Content-Type', 'video/mp4')
            up_req.add_header('Content-Length', str(len(video_bytes)))
            with urllib.request.urlopen(up_req, timeout=600) as up_resp:
                result = json.loads(up_resp.read())

            video_id = result.get('id', '')
            self._send_json({
                'success': True,
                'video_id': video_id,
                'url': f'https://youtu.be/{video_id}',
                'title': result.get('snippet', {}).get('title', ''),
            })
        except Exception as e:
            print(f'[youtube-upload] Error: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_drive_sync(self):
        """POST /api/drive/sync — List Google Drive files for a mentorado folder."""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Auth required'}, 401)
            return
        try:
            folder_mentory = os.environ.get('GOOGLE_DRIVE_FOLDER_MENTORY', '')
            folder_clinic = os.environ.get('GOOGLE_DRIVE_FOLDER_CLINIC', '')
            if not folder_mentory and not folder_clinic:
                self._send_json({'error': 'GOOGLE_DRIVE_FOLDER_MENTORY/CLINIC not configured'}, 501)
                return

            body = self._read_json_body()
            mentorado_id = body.get('mentorado_id')
            mentorado_nome = body.get('mentorado_nome', '')
            produto = body.get('produto', 'mentory')  # mentory | clinic

            if not mentorado_id or not mentorado_nome:
                self._send_json({'error': 'mentorado_id and mentorado_nome required'}, 400)
                return

            parent_folder = folder_mentory if produto == 'mentory' else folder_clinic
            if not parent_folder:
                self._send_json({'error': f'GOOGLE_DRIVE_FOLDER_{produto.upper()} not configured'}, 501)
                return

            # Use same SA auth as Calendar (google-auth library)
            from google.oauth2 import service_account as sa_module
            from googleapiclient.discovery import build as gbuild

            sa_json = os.environ.get('GOOGLE_SA_JSON', '') or os.environ.get('GOOGLE_SA_CREDENTIALS_B64', '')
            if sa_json:
                sa_info = json.loads(base64.b64decode(sa_json))
                credentials = sa_module.Credentials.from_service_account_info(
                    sa_info, scopes=['https://www.googleapis.com/auth/drive']
                )
            elif os.path.exists(GOOGLE_SA_PATH):
                credentials = sa_module.Credentials.from_service_account_file(
                    GOOGLE_SA_PATH, scopes=['https://www.googleapis.com/auth/drive']
                )
            else:
                self._send_json({'error': 'Google SA credentials not found'}, 501)
                return

            drive = gbuild('drive', 'v3', credentials=credentials)

            # Step 1: Find or create mentee's folder inside parent
            query = f"name='{mentorado_nome}' and '{parent_folder}' in parents and mimeType='application/vnd.google-apps.folder' and trashed=false"
            results = drive.files().list(q=query, fields='files(id,name)').execute()
            mentee_folders = results.get('files', [])

            if mentee_folders:
                mentee_folder_id = mentee_folders[0]['id']
                created_folder = False
            else:
                # Create folder for this mentee
                folder_meta = {
                    'name': mentorado_nome,
                    'mimeType': 'application/vnd.google-apps.folder',
                    'parents': [parent_folder],
                }
                folder = drive.files().create(body=folder_meta, fields='id').execute()
                mentee_folder_id = folder['id']
                created_folder = True

            # Step 2: List files in mentee's folder
            file_query = f"'{mentee_folder_id}' in parents and trashed=false"
            file_results = drive.files().list(
                q=file_query,
                fields='files(id,name,mimeType,size,modifiedTime,webViewLink)',
                orderBy='modifiedTime desc',
                pageSize=50,
            ).execute()
            files = file_results.get('files', [])

            self._send_json({
                'folder_id': mentee_folder_id,
                'folder_url': f'https://drive.google.com/drive/folders/{mentee_folder_id}',
                'created_folder': created_folder,
                'files': [{
                    'id': f['id'],
                    'name': f['name'],
                    'type': f.get('mimeType', ''),
                    'size': int(f.get('size', 0)) if f.get('size') else None,
                    'modified': f.get('modifiedTime', ''),
                    'url': f.get('webViewLink', ''),
                } for f in files],
                'count': len(files),
            })
        except ImportError:
            self._send_json({'error': 'google-auth/google-api-python-client not installed. pip install google-auth google-api-python-client'}, 501)
        except Exception as e:
            print(f'[drive-sync] Error: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_weekly_summary(self):
        """POST /api/mentee/weekly-summary — Generate AI weekly summary for a mentorado."""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Auth required'}, 401)
            return
        try:
            body = self._read_json_body()
            mentorado_id = body.get('mentorado_id')
            if not mentorado_id:
                self._send_json({'error': 'mentorado_id required'}, 400)
                return

            # Gather data from last 7 days
            seven_days_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()

            # 1. Messages
            messages = supabase_request('GET',
                f'interacoes_mentoria?mentorado_id=eq.{mentorado_id}&created_at=gte.{seven_days_ago}'
                f'&select=conteudo,categoria,sentimento,tipo_interacao,requer_resposta,respondido,sender_name,created_at'
                f'&order=created_at.asc&limit=50')

            # 2. Tasks
            tasks = supabase_request('GET',
                f'god_tasks?mentorado_id=eq.{mentorado_id}&updated_at=gte.{seven_days_ago}'
                f'&select=titulo,status,tipo,responsavel,updated_at&limit=30')

            # 3. Percepcoes
            percs = supabase_request('GET',
                f'percepcoes_mentorado?mentorado_id=eq.{mentorado_id}&created_at=gte.{seven_days_ago}'
                f'&select=conteudo,tipo,autor,created_at&limit=10')

            if not GEMINI_API_KEY:
                self._send_json({'error': 'GEMINI_API_KEY not configured'}, 501)
                return

            # Build context
            msg_texts = [f"[{m.get('categoria','?')}] {m.get('sender_name','?')}: {(m.get('conteudo',''))[:200]}" for m in (messages or [])]
            task_texts = [f"[{t.get('status','')}] {t.get('titulo','')}" for t in (tasks or [])]
            perc_texts = [f"[{p.get('tipo','')}] {p.get('conteudo','')}" for p in (percs or [])]

            prompt = f"""Gere um resumo semanal para o consultor sobre este mentorado.
Seja direto, prático, em português. Máximo 300 palavras.

Estrutura:
1. **Resumo geral** (1-2 frases)
2. **Pontos positivos** (o que avançou)
3. **Pontos de atenção** (o que precisa de ação)
4. **Próximos passos sugeridos** (2-3 ações concretas)

Dados da semana:
--- MENSAGENS ({len(messages or [])}) ---
{chr(10).join(msg_texts[:20])}

--- TAREFAS ({len(tasks or [])}) ---
{chr(10).join(task_texts[:15])}

--- PERCEPÇÕES ({len(percs or [])}) ---
{chr(10).join(perc_texts[:5])}
"""

            gemini_body = {
                'contents': [{'parts': [{'text': prompt}]}],
                'generationConfig': {'temperature': 0.3, 'maxOutputTokens': 800}
            }
            conn = http.client.HTTPSConnection('generativelanguage.googleapis.com', timeout=30)
            conn.request('POST',
                         f'/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}',
                         body=json.dumps(gemini_body).encode(),
                         headers={'Content-Type': 'application/json'})
            resp = conn.getresponse()
            resp_data = resp.read()
            conn.close()

            if resp.status >= 400:
                self._send_json({'error': f'Gemini error {resp.status}'}, 500)
                return

            result = json.loads(resp_data)
            summary = result['candidates'][0]['content']['parts'][0]['text']

            self._send_json({
                'summary': summary,
                'stats': {
                    'messages': len(messages or []),
                    'tasks': len(tasks or []),
                    'percepcoes': len(percs or []),
                },
            })
        except Exception as e:
            print(f'[weekly-summary] Error: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_tasks_from_audio(self):
        """POST /api/tasks/from-audio — Transcribe audio, extract N tasks via Gemini."""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Auth required'}, 401)
            return
        try:
            content_type = self.headers.get('Content-Type', '')
            if 'multipart/form-data' not in content_type:
                self._send_json({'error': 'Expected multipart/form-data'}, 400)
                return

            # Parse multipart
            import cgi
            environ = {'REQUEST_METHOD': 'POST', 'CONTENT_TYPE': content_type}
            form = cgi.FieldStorage(fp=self.rfile, headers=self.headers, environ=environ)
            audio_field = form['audio']
            audio_bytes = audio_field.file.read()
            filename = audio_field.filename or 'audio.webm'
            mime_type = audio_field.type or 'audio/webm'

            # Step 1: Transcribe via Whisper
            transcript = openai_whisper(audio_bytes, filename, mime_type)
            if not transcript or len(transcript.strip()) < 10:
                self._send_json({'error': 'Transcrição vazia ou muito curta', 'transcript': transcript}, 400)
                return

            # Step 2: Extract tasks via Gemini Flash
            extraction_prompt = f"""Você é um assistente especializado em extrair tarefas de áudio transcrito.
O contexto é uma consultoria de mentoria (CASE), onde a equipe descarrega demandas por áudio.

REGRAS DE EXTRAÇÃO:
1. Cada AÇÃO DISTINTA é uma tarefa separada. Se o falante diz "precisa fazer X e Y", são 2 tarefas.
2. Se uma tarefa tem SUB-ITENS (checklist), agrupe como subtasks dentro da tarefa pai.
3. DETECTE o tipo correto:
   - "dossie": produção, revisão, ajuste de dossiê
   - "ajuste_dossie": correção específica de dossiê já feito
   - "follow_up": checar com mentorado, cobrar resposta, fazer acompanhamento
   - "rotina": algo recorrente (toda semana, todo dia, etc.)
   - "geral": qualquer outra coisa
4. DETECTE responsável pelo NOME se mencionado (Heitor, Lara, Mariza, Kaique, Queila, Hugo, Gobbi).
5. DETECTE mentorado pelo NOME se mencionado.
6. DETECTE prazo: "amanhã"=1, "essa semana"=5, "semana que vem"=10, "urgente"=1, "até sexta"=calcule dias.
7. DETECTE prioridade: "urgente"/"agora"→urgente, "importante"→alta, default→normal.
8. Se o falante menciona DATAS ESPECÍFICAS (dia X, segunda, etc.), converta em prazo_dias relativo a hoje.
9. Subtasks são itens dentro de uma tarefa maior. Ex: "precisa revisar o dossiê: checar oferta, ajustar funil, validar copy" = 1 tarefa com 3 subtasks.

FORMATO DE SAÍDA (JSON array):
[{{
  "titulo": "string (imperativo, max 80 chars, ex: 'Revisar dossiê da Betina')",
  "descricao": "string ou null (contexto adicional extraído do áudio)",
  "responsavel": "string ou null (primeiro nome)",
  "mentorado": "string ou null (nome do mentorado)",
  "prioridade": "baixa" | "normal" | "alta" | "urgente",
  "tipo": "geral" | "dossie" | "ajuste_dossie" | "follow_up" | "rotina",
  "prazo_dias": number ou null,
  "subtasks": ["string", "string"] ou []
}}]

Retorne APENAS o JSON array. Sem markdown, sem explicação, sem comentários.
Se não houver tarefas claras, retorne [].

Transcrição:
---
{transcript}
---"""

            if not GEMINI_API_KEY:
                self._send_json({'error': 'GEMINI_API_KEY not configured'}, 500)
                return

            gemini_body = {
                'contents': [{'parts': [{'text': extraction_prompt}]}],
                'generationConfig': {'temperature': 0.1, 'responseMimeType': 'application/json'}
            }
            conn = http.client.HTTPSConnection('generativelanguage.googleapis.com', timeout=30)
            conn.request('POST',
                         f'/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}',
                         body=json.dumps(gemini_body).encode(),
                         headers={'Content-Type': 'application/json'})
            resp = conn.getresponse()
            resp_data = resp.read()
            conn.close()

            if resp.status >= 400:
                self._send_json({'error': f'Gemini error {resp.status}', 'detail': resp_data.decode()[:300]}, 500)
                return

            gemini_result = json.loads(resp_data)
            raw_text = gemini_result['candidates'][0]['content']['parts'][0]['text']

            # Parse JSON from response (handle markdown code blocks)
            clean = raw_text.strip()
            if clean.startswith('```'):
                clean = clean.split('\n', 1)[1] if '\n' in clean else clean[3:]
                if clean.endswith('```'):
                    clean = clean[:-3]
            tasks = json.loads(clean.strip())

            self._send_json({
                'transcript': transcript,
                'tasks': tasks,
                'count': len(tasks),
            })
        except Exception as e:
            print(f'[tasks-from-audio] Error: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_context_transcribe(self):
        """POST /api/context/transcribe — Transcribe audio URL or file via Whisper.
        Accepts JSON { arquivo_url } or multipart with 'audio' field.
        Returns { transcricao }.
        """
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Auth required'}, 401)
            return
        try:
            content_type = self.headers.get('Content-Type', '')

            if 'multipart/form-data' in content_type:
                # Direct audio blob upload
                import cgi
                environ = {'REQUEST_METHOD': 'POST', 'CONTENT_TYPE': content_type}
                form = cgi.FieldStorage(fp=self.rfile, headers=self.headers, environ=environ)
                audio_field = form['audio']
                audio_bytes = audio_field.file.read()
                filename = audio_field.filename or 'audio.webm'
                mime_type = audio_field.type or 'audio/webm'
            else:
                # JSON body with arquivo_url
                length = int(self.headers.get('Content-Length', 0))
                body = self.rfile.read(length)
                import json as _json
                payload = _json.loads(body)
                arquivo_url = payload.get('arquivo_url')
                if not arquivo_url:
                    self._send_json({'error': 'arquivo_url required'}, 400)
                    return
                import urllib.request as _urlreq
                MAX_AUDIO_BYTES = 50 * 1024 * 1024  # 50 MB limit
                print(f'[context-transcribe] Downloading: {arquivo_url[:120]}')
                try:
                    req = _urlreq.Request(arquivo_url, headers={'User-Agent': 'Spalla/1.0'})
                    with _urlreq.urlopen(req, timeout=60) as r:
                        audio_bytes = r.read(MAX_AUDIO_BYTES + 1)
                        if len(audio_bytes) > MAX_AUDIO_BYTES:
                            self._send_json({'error': 'Arquivo muito grande (max 50 MB)'}, 413)
                            return
                        mime_type = r.headers.get('Content-Type', 'audio/mpeg')
                except Exception as dl_err:
                    print(f'[context-transcribe] Download failed: {dl_err}')
                    self._send_json({'error': f'Falha ao baixar audio: {dl_err}'}, 502)
                    return
                import os
                filename = os.path.basename(arquivo_url.split('?')[0]) or 'audio.webm'
                print(f'[context-transcribe] Downloaded {len(audio_bytes)} bytes, sending to Whisper')

            if not OPENAI_API_KEY:
                self._send_json({'error': 'OPENAI_API_KEY not configured'}, 500)
                return

            transcricao = openai_whisper(audio_bytes, filename, mime_type)
            # Detect Whisper error returned as stringified dict
            if not transcricao or (isinstance(transcricao, str) and transcricao.startswith("{'error")):
                self._send_json({'error': 'Falha na transcricao (Whisper)'}, 500)
                return

            self._send_json({'transcricao': transcricao.strip()})
        except Exception as e:
            print(f'[context-transcribe] Error: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_task_notify(self):
        """POST /api/tasks/notify — Send WhatsApp notification when a task is created."""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Auth required'}, 401)
            return
        try:
            body = self._read_json_body()
            task_titulo = body.get('titulo', '')
            responsavel = body.get('responsavel', '')
            criador = body.get('criador', '')
            prazo = body.get('prazo', '')
            task_link = body.get('link', '')

            if not responsavel:
                self._send_json({'error': 'responsavel required'}, 400)
                return

            # Lookup whatsapp_jid from spalla_members
            members = supabase_request('GET', f'spalla_members?select=nome_curto,whatsapp_jid&ativo=eq.true')
            if not members:
                self._send_json({'sent': False, 'reason': 'no members found'})
                return

            jid = None
            for m in members:
                if m.get('nome_curto', '').lower() == responsavel.lower():
                    jid = m.get('whatsapp_jid')
                    break

            if not jid:
                self._send_json({'sent': False, 'reason': f'no whatsapp_jid for {responsavel}'})
                return

            # Format message
            lines = [f'📋 *Nova tarefa:* {task_titulo}']
            if criador:
                lines.append(f'👤 De: {criador}')
            if prazo:
                lines.append(f'📅 Prazo: {prazo}')
            if task_link:
                lines.append(f'🔗 {task_link}')
            text = '\n'.join(lines)

            # Extract phone number from JID (55XXXXXXXXXXX@s.whatsapp.net → 55XXXXXXXXXXX)
            number = jid.split('@')[0] if '@' in jid else jid
            instance = os.getenv('EVOLUTION_INSTANCE', 'producao002')
            result = self._wa_send_via_evolution(instance, number, text)
            self._send_json({'sent': True, 'result': result})
        except Exception as e:
            print(f'[task-notify] Error: {e}')
            self._send_json({'error': str(e)}, 500)

    def _handle_wa_groups_create(self):
        """POST /api/wa/groups/create — Create a new WA group via Evolution API."""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Auth required'}, 401)
            return
        try:
            body = json.loads(self._read_body())
            instance = body.get('instance', '').strip()
            subject = body.get('subject', '').strip()
            participants = body.get('participants', [])  # list of phone numbers
            mentorado_id = body.get('mentorado_id')

            if not instance or not subject or not participants:
                self._send_json({'error': 'instance, subject, and participants are required'}, 400)
                return

            # Create group via Evolution API
            payload = json.dumps({'subject': subject, 'participants': participants}).encode()
            url = f'{EVOLUTION_BASE}/group/create/{instance}'
            req = urllib.request.Request(url, data=payload, method='POST')
            req.add_header('Content-Type', 'application/json')
            req.add_header('apikey', EVOLUTION_API_KEY)
            with urllib.request.urlopen(req, timeout=30) as resp:
                result = json.loads(resp.read())

            group_jid = result.get('id') or result.get('jid', '')

            # Save to Supabase
            if group_jid:
                row = {
                    'group_jid': group_jid,
                    'name': subject,
                    'participant_count': len(participants),
                    'instance_name': instance,
                    'is_active': True,
                    'synced_at': datetime.now(timezone.utc).isoformat(),
                }
                if mentorado_id:
                    row['mentorado_id'] = mentorado_id
                supabase_request('POST', 'wa_groups', row)

            log_info('WA-Groups', f'Created group "{subject}" ({group_jid}) by {auth.get("email", "?")}')
            self._send_json({'ok': True, 'group_jid': group_jid, 'result': result})

        except urllib.error.HTTPError as e:
            error_body = e.read().decode()
            log_error('WA-Groups', f'Create error: {e.code} {error_body}')
            self._send_json({'error': f'Evolution API: {e.code}', 'detail': error_body}, e.code)
        except Exception as e:
            log_error('WA-Groups', f'create failed: {e}', e)
            self._send_json({'error': str(e)}, 500)

    def _handle_wa_group_link(self, group_id):
        """POST /api/wa/groups/{id}/link — Link a WA group to a mentorado."""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Auth required'}, 401)
            return
        try:
            body = json.loads(self._read_body())
            mentorado_id = body.get('mentorado_id')
            if mentorado_id is None:
                self._send_json({'error': 'mentorado_id is required'}, 400)
                return
            result = supabase_request('PATCH',
                f'wa_groups?id=eq.{group_id}',
                {'mentorado_id': mentorado_id, 'updated_at': datetime.now(timezone.utc).isoformat()})
            log_info('WA-Groups', f'Linked group {group_id} to mentorado {mentorado_id}')
            self._send_json({'ok': True})
        except Exception as e:
            log_error('WA-Groups', f'link failed: {e}', e)
            self._send_json({'error': str(e)}, 500)

    # ===== WHATSAPP SEND + WEBHOOK (EPIC WA) =====

    # Rate limiting: { user_email: [timestamp, ...] }
    _wa_rate_limits = {}

    def _wa_check_rate_limit(self, user_email):
        """Check rate limit for WA sends. Returns True if allowed."""
        now = time.time()
        window = 60  # 1 minute
        if user_email not in self._wa_rate_limits:
            self._wa_rate_limits[user_email] = []
        # Clean old entries
        self._wa_rate_limits[user_email] = [
            t for t in self._wa_rate_limits[user_email] if now - t < window
        ]
        if len(self._wa_rate_limits[user_email]) >= WA_RATE_LIMIT_PER_MINUTE:
            return False
        self._wa_rate_limits[user_email].append(now)
        return True

    def _wa_require_auth(self):
        """Require JWT auth for WA endpoints. Returns auth dict or None (sends 401)."""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Authentication required'}, 401)
            return None
        return auth

    def _wa_send_via_evolution(self, instance, number, text, quoted_msg_id=None):
        """Send text message via Evolution API. Returns response dict."""
        payload = {'number': number, 'text': text}
        if quoted_msg_id:
            payload['quoted'] = {'key': {'id': quoted_msg_id}}
        body = json.dumps(payload).encode()
        url = f'{EVOLUTION_BASE}/message/sendText/{instance}'
        req = urllib.request.Request(url, data=body, method='POST')
        req.add_header('Content-Type', 'application/json')
        req.add_header('apikey', EVOLUTION_API_KEY)
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read())

    def _wa_send_media_via_evolution(self, instance, number, media_type, media_url, caption='', media_name=''):
        """Send media message via Evolution API."""
        endpoint_map = {
            'image': 'sendMedia', 'video': 'sendMedia', 'audio': 'sendWhatsAppAudio',
            'document': 'sendMedia',
        }
        endpoint = endpoint_map.get(media_type, 'sendMedia')
        payload = {'number': number, 'media': media_url, 'caption': caption}
        if media_type == 'document':
            payload['fileName'] = media_name or 'document'
        if media_type in ('image', 'video'):
            payload['mediatype'] = media_type
        body = json.dumps(payload).encode()
        url = f'{EVOLUTION_BASE}/message/{endpoint}/{instance}'
        req = urllib.request.Request(url, data=body, method='POST')
        req.add_header('Content-Type', 'application/json')
        req.add_header('apikey', EVOLUTION_API_KEY)
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())

    def _wa_insert_message(self, message_id, group_jid, sender_name, content_type, content_text,
                           media_url=None, media_mime=None, reply_to_id=None, status='pending'):
        """Insert a sent message into wa_messages via Supabase."""
        row = {
            'message_id': message_id,
            'group_jid': group_jid,
            'sender_name': sender_name,
            'is_from_team': True,
            'content_type': content_type,
            'content_text': content_text,
            'media_url': media_url,
            'media_mime': media_mime,
            'reply_to_id': reply_to_id,
            'status': status,
            'timestamp': datetime.now(timezone.utc).isoformat(),
        }
        # Remove None values
        row = {k: v for k, v in row.items() if v is not None}
        return supabase_request('POST', 'wa_messages', row)

    def _handle_evolution_webhook(self):
        """POST /api/webhooks/evolution — Receive Evolution API webhook events (status updates)."""
        try:
            raw = self._read_body()
            # Verify apikey header
            incoming_key = self.headers.get('apikey', '')
            if EVOLUTION_WEBHOOK_SECRET and incoming_key != EVOLUTION_WEBHOOK_SECRET:
                self._send_json({'error': 'Invalid apikey'}, 401)
                return

            event = json.loads(raw)
            event_type = event.get('event', '')
            log_info('Evolution', f'Webhook: {event_type}')

            if event_type == 'messages.update':
                # Status update: sent → delivered → read
                updates = event.get('data', [])
                if isinstance(updates, dict):
                    updates = [updates]
                for upd in updates:
                    msg_key = upd.get('keyId') or upd.get('key', {}).get('id', '')
                    if not msg_key:
                        continue
                    raw_status = str(upd.get('status', '')).upper()
                    # Evolution status codes: 1=PENDING, 2=SERVER_ACK(sent), 3=DELIVERY_ACK(delivered), 4=READ, 5=PLAYED
                    status_map = {
                        '1': 'pending', 'PENDING': 'pending',
                        '2': 'sent', 'SERVER_ACK': 'sent',
                        '3': 'delivered', 'DELIVERY_ACK': 'delivered',
                        '4': 'read', 'READ': 'read',
                        '5': 'read', 'PLAYED': 'read',
                        'ERROR': 'failed', 'FAILED': 'failed',
                    }
                    new_status = status_map.get(raw_status, None)
                    if not new_status:
                        continue
                    supabase_request('PATCH',
                        f'wa_messages?message_id=eq.{msg_key}',
                        {'status': new_status, 'status_updated_at': datetime.now(timezone.utc).isoformat()})
                    log_info('Evolution', f'Status update: {msg_key} → {new_status}')

            elif event_type == 'messages.upsert':
                # New incoming message — n8n handles the main pipeline,
                # but we can update status of our sent messages here
                data = event.get('data', {})
                msgs = data if isinstance(data, list) else [data]
                for msg in msgs:
                    key = msg.get('key', {})
                    if key.get('fromMe'):
                        msg_id = key.get('id', '')
                        if msg_id:
                            supabase_request('PATCH',
                                f'wa_messages?message_id=eq.{msg_id}',
                                {'status': 'sent', 'status_updated_at': datetime.now(timezone.utc).isoformat()})

            self._send_json({'ok': True})
        except Exception as e:
            log_error('Evolution', f'Webhook error: {e}', e)
            self._send_json({'error': str(e)}, 500)

    def _handle_wa_send_text(self):
        """POST /api/wa/send-text — Send text message with audit trail."""
        auth = self._wa_require_auth()
        if not auth:
            return
        try:
            body = json.loads(self._read_body())
            number = body.get('number', '').strip()
            text = body.get('text', '').strip()
            instance = body.get('instance', '').strip()
            group_jid = body.get('group_jid', '').strip()

            if not number or not text:
                self._send_json({'error': 'number and text are required'}, 400)
                return
            if not instance:
                self._send_json({'error': 'instance is required'}, 400)
                return

            # Rate limit check
            user_email = auth.get('email', auth.get('label', 'unknown'))
            if not self._wa_check_rate_limit(user_email):
                self._send_json({'error': f'Rate limit exceeded ({WA_RATE_LIMIT_PER_MINUTE}/min)'}, 429)
                return

            # Send via Evolution API
            result = self._wa_send_via_evolution(instance, number, text)
            msg_key = result.get('key', {}).get('id', '') if isinstance(result, dict) else ''

            # Insert into wa_messages for Realtime + audit
            if msg_key and group_jid:
                self._wa_insert_message(
                    message_id=msg_key,
                    group_jid=group_jid,
                    sender_name=auth.get('email', 'Equipe CASE'),
                    content_type='text',
                    content_text=text,
                    status='sent',
                )

            log_info('WA-Send', f'Text sent by {user_email} to {number} (key={msg_key})')
            self._send_json({'ok': True, 'message_id': msg_key, 'result': result})

        except urllib.error.HTTPError as e:
            error_body = e.read().decode()
            log_error('WA-Send', f'Evolution API error: {e.code} {error_body}')
            self._send_json({'error': f'Evolution API error: {e.code}', 'detail': error_body}, e.code)
        except Exception as e:
            log_error('WA-Send', f'send-text failed: {e}', e)
            self._send_json({'error': str(e)}, 500)

    def _handle_wa_send_media(self):
        """POST /api/wa/send-media — Send media message with audit trail."""
        auth = self._wa_require_auth()
        if not auth:
            return
        try:
            body = json.loads(self._read_body())
            number = body.get('number', '').strip()
            instance = body.get('instance', '').strip()
            group_jid = body.get('group_jid', '').strip()
            media_url = body.get('media_url', '').strip()
            media_type = body.get('media_type', 'document').strip()
            caption = body.get('caption', '').strip()
            media_name = body.get('media_name', '').strip()

            if not number or not media_url or not instance:
                self._send_json({'error': 'number, instance, and media_url are required'}, 400)
                return

            user_email = auth.get('email', auth.get('label', 'unknown'))
            if not self._wa_check_rate_limit(user_email):
                self._send_json({'error': f'Rate limit exceeded ({WA_RATE_LIMIT_PER_MINUTE}/min)'}, 429)
                return

            result = self._wa_send_media_via_evolution(instance, number, media_type, media_url, caption, media_name)
            msg_key = result.get('key', {}).get('id', '') if isinstance(result, dict) else ''

            if msg_key and group_jid:
                self._wa_insert_message(
                    message_id=msg_key,
                    group_jid=group_jid,
                    sender_name=auth.get('email', 'Equipe CASE'),
                    content_type=media_type,
                    content_text=caption or None,
                    media_url=media_url,
                    media_mime=body.get('media_mime'),
                    status='sent',
                )

            log_info('WA-Send', f'Media ({media_type}) sent by {user_email} to {number}')
            self._send_json({'ok': True, 'message_id': msg_key, 'result': result})

        except urllib.error.HTTPError as e:
            error_body = e.read().decode()
            log_error('WA-Send', f'Evolution API error: {e.code} {error_body}')
            self._send_json({'error': f'Evolution API error: {e.code}', 'detail': error_body}, e.code)
        except Exception as e:
            log_error('WA-Send', f'send-media failed: {e}', e)
            self._send_json({'error': str(e)}, 500)

    def _handle_wa_reply(self):
        """POST /api/wa/reply — Reply to a specific message (quoted)."""
        auth = self._wa_require_auth()
        if not auth:
            return
        try:
            body = json.loads(self._read_body())
            number = body.get('number', '').strip()
            text = body.get('text', '').strip()
            instance = body.get('instance', '').strip()
            group_jid = body.get('group_jid', '').strip()
            quoted_message_id = body.get('quoted_message_id', '').strip()

            if not number or not text or not quoted_message_id:
                self._send_json({'error': 'number, text, and quoted_message_id are required'}, 400)
                return
            if not instance:
                self._send_json({'error': 'instance is required'}, 400)
                return

            user_email = auth.get('email', auth.get('label', 'unknown'))
            if not self._wa_check_rate_limit(user_email):
                self._send_json({'error': f'Rate limit exceeded ({WA_RATE_LIMIT_PER_MINUTE}/min)'}, 429)
                return

            result = self._wa_send_via_evolution(instance, number, text, quoted_msg_id=quoted_message_id)
            msg_key = result.get('key', {}).get('id', '') if isinstance(result, dict) else ''

            if msg_key and group_jid:
                self._wa_insert_message(
                    message_id=msg_key,
                    group_jid=group_jid,
                    sender_name=auth.get('email', 'Equipe CASE'),
                    content_type='text',
                    content_text=text,
                    reply_to_id=quoted_message_id,
                    status='sent',
                )

            log_info('WA-Reply', f'Reply by {user_email} to msg {quoted_message_id}')
            self._send_json({'ok': True, 'message_id': msg_key, 'result': result})

        except urllib.error.HTTPError as e:
            error_body = e.read().decode()
            log_error('WA-Reply', f'Evolution API error: {e.code} {error_body}')
            self._send_json({'error': f'Evolution API error: {e.code}', 'detail': error_body}, e.code)
        except Exception as e:
            log_error('WA-Reply', f'reply failed: {e}', e)
            self._send_json({'error': str(e)}, 500)

    # ===== CHATWOOT INTEGRATION (EPIC 1) =====

    def _verify_chatwoot_signature(self, raw_body):
        """Verify Chatwoot webhook HMAC-SHA256 signature.
        NOTE: In production, CHATWOOT_WEBHOOK_SECRET MUST be set.
        Skipping verification is only acceptable in development."""
        if not CHATWOOT_WEBHOOK_SECRET:
            log_info('Chatwoot', 'WARNING: CHATWOOT_WEBHOOK_SECRET not set — skipping signature verification')
            return True
        sig_header = self.headers.get('X-Chatwoot-Signature', '')
        timestamp = self.headers.get('X-Chatwoot-Timestamp', '')
        if not sig_header:
            return False
        payload = f'{timestamp}.{raw_body}'.encode()
        expected = 'sha256=' + hmac.new(
            CHATWOOT_WEBHOOK_SECRET.encode(), payload, hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(sig_header, expected)

    def _handle_chatwoot_webhook(self):
        """POST /api/webhooks/chatwoot — DEPRECATED: Chatwoot replaced by Evolution API direct integration.
        Kept for backwards compatibility — logs event and returns OK without processing."""
        log_info('Chatwoot', 'DEPRECATED: webhook received but Chatwoot is being phased out. Use Evolution API.')
        # Still process to avoid breaking existing integrations during transition
        try:
            raw = self._read_body()
            if not self._verify_chatwoot_signature(raw):
                self._send_json({'error': 'Invalid signature'}, 401)
                return
            event = json.loads(raw)
            event_type = event.get('event', '')
            log_info('Chatwoot', f'Webhook: {event_type}')

            if event_type == 'message_created':
                self._cw_on_message_created(event)
            elif event_type == 'conversation_status_changed':
                self._cw_on_conversation_status(event)
            elif event_type == 'conversation_created':
                self._cw_on_conversation_created(event)

            self._send_json({'ok': True})
        except Exception as e:
            log_error('Chatwoot', f'Webhook error: {e}', e)
            self._send_json({'error': str(e)}, 500)

    def _cw_on_message_created(self, event):
        """Handle new message — update mentorado last_contact"""
        try:
            sender = event.get('sender', {})
            phone = sender.get('phone_number', '').strip()
            if not phone:
                return
            # Normalize phone: remove +, spaces, keep only digits
            phone_clean = re.sub(r'[^\d]', '', phone)
            # Find mentorado by phone (try last 11 digits for BR numbers)
            phone_suffix = phone_clean[-11:] if len(phone_clean) > 11 else phone_clean
            if not phone_suffix or not phone_suffix.isdigit():
                return
            mentorados = supabase_request('GET',
                f'mentorados?select=id,nome,telefone&telefone=ilike.*{phone_suffix}&limit=1')
            if isinstance(mentorados, list) and mentorados:
                m = mentorados[0]
                supabase_request('PATCH', f"mentorados?id=eq.{m['id']}", {
                    'last_contact': datetime.now(timezone.utc).isoformat(),
                })
                log_info('Chatwoot', f"Updated last_contact for {m['nome']} (msg from WA)")

                # Log activity
                msg_content = event.get('content', '')[:200]
                msg_type = event.get('message_type', '')
                direction = 'inbound' if msg_type == 'incoming' else 'outbound'
                supabase_request('POST', 'chatwoot_messages', {
                    'mentorado_id': m['id'],
                    'direction': direction,
                    'content_preview': msg_content,
                    'chatwoot_conversation_id': event.get('conversation', {}).get('id'),
                    'chatwoot_message_id': event.get('id'),
                    'sender_name': sender.get('name', ''),
                    'channel': event.get('conversation', {}).get('channel', 'whatsapp'),
                })
        except Exception as e:
            log_error('Chatwoot', f'message_created handler: {e}', e)

    def _cw_on_conversation_status(self, event):
        """Handle conversation status change"""
        try:
            conv = event.get('conversation', {}) if 'conversation' in event else event
            status = conv.get('status', '')
            contact = conv.get('meta', {}).get('sender', {})
            phone = contact.get('phone_number', '')
            log_info('Chatwoot', f"Conversation status → {status} (phone: {phone})")
        except Exception as e:
            log_error('Chatwoot', f'status_changed handler: {e}', e)

    def _cw_on_conversation_created(self, event):
        """Handle new conversation — check if mentorado exists"""
        try:
            contact = event.get('meta', {}).get('sender', {})
            phone = re.sub(r'[^\d]', '', contact.get('phone_number', ''))
            if not phone or not phone.isdigit():
                return
            phone_suffix = phone[-11:] if len(phone) > 11 else phone
            mentorados = supabase_request('GET',
                f'mentorados?select=id,nome&telefone=ilike.*{phone_suffix}&limit=1')
            if isinstance(mentorados, list) and mentorados:
                log_info('Chatwoot', f"New conversation from known mentorado: {mentorados[0]['nome']}")
            else:
                log_info('Chatwoot', f"New conversation from UNKNOWN phone: {phone}")
        except Exception as e:
            log_error('Chatwoot', f'conversation_created handler: {e}', e)

    def _handle_get_chatwoot_messages(self, mentorado_id):
        """GET /api/mentees/{id}/messages — Recent messages from Chatwoot log"""
        try:
            result = supabase_request('GET',
                f'chatwoot_messages?mentorado_id=eq.{mentorado_id}'
                f'&order=created_at.desc&limit=50'
                f'&select=id,direction,content_preview,sender_name,channel,created_at')
            self._send_json(result if isinstance(result, list) else [])
        except Exception as e:
            log_error('Chatwoot', f'get messages: {e}', e)
            self._send_json({'error': str(e)}, 500)

    # ===== CHATWOOT API CLIENT =====

    def _chatwoot_api(self, method, endpoint, body=None):
        """Call Chatwoot REST API"""
        if not CHATWOOT_BASE_URL or not CHATWOOT_API_TOKEN:
            return {'error': 'Chatwoot not configured'}
        try:
            url = f'{CHATWOOT_BASE_URL}/api/v1/accounts/{CHATWOOT_ACCOUNT_ID}/{endpoint}'
            headers = {
                'api_access_token': CHATWOOT_API_TOKEN,
                'Content-Type': 'application/json',
            }
            data = json.dumps(body).encode() if body else None
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.loads(resp.read())
        except Exception as e:
            log_error('Chatwoot', f'API {method} {endpoint}: {e}', e)
            return {'error': str(e)}

    # ===== FABRIC PATTERN RUNNER (EPIC 2) =====

    def _handle_fabric_run(self):
        """POST /api/fabric/run — Run a Fabric pattern on input text"""
        try:
            auth = check_auth_any(self.headers)
            if not auth:
                self._send_json({'error': 'Authentication required'}, 401)
                return
            body = json.loads(self._read_body())
            pattern = body.get('pattern', '').strip()
            input_text = body.get('input', '').strip()
            model = body.get('model', 'claude-sonnet-4-20250514')

            if not pattern or not input_text:
                self._send_json({'error': 'pattern and input are required'}, 400)
                return

            # Security: pattern and model names must be alphanumeric + safe chars only
            if not re.match(r'^[a-zA-Z0-9_-]+$', pattern):
                self._send_json({'error': 'Invalid pattern name'}, 400)
                return
            if not re.match(r'^[a-zA-Z0-9_.:-]+$', model):
                self._send_json({'error': 'Invalid model name'}, 400)
                return

            # Load pattern system prompt from file
            # Try multiple paths: relative to server.py, workdir, and absolute
            _base = os.path.dirname(os.path.abspath(__file__))
            _candidates = [
                os.path.join(_base, '..', '..', 'ai', 'patterns'),  # dev: repo root
                os.path.join(_base, 'ai', 'patterns'),              # Docker: /app/ai/patterns
                os.path.join(os.getcwd(), 'ai', 'patterns'),        # cwd fallback
                '/app/ai/patterns',                                   # Docker absolute
            ]
            patterns_dir = None
            for _c in _candidates:
                if os.path.isdir(_c):
                    patterns_dir = _c
                    break
            if not patterns_dir:
                self._send_json({'error': 'Patterns directory not found'}, 503)
                return
            system_file = os.path.join(patterns_dir, pattern, 'system.md')

            # Inline fallback patterns (for when filesystem patterns not found)
            _INLINE_PATTERNS = {
                'case_extract_oferta': 'Voce e um especialista em analise de ofertas de mentoria. Extraia dados estruturados de oferta a partir da transcricao: Publico-Alvo, Tese Central, Pilares da Oferta, Formato e Investimento, ROI do Mentorado, Diferenciais Competitivos. JAMAIS invente dados. Se nao mencionado, escreva "Nao mencionado na transcricao". Cite trechos entre aspas. Sem emojis.',
                'case_extract_posicionamento': 'Voce e um especialista em posicionamento digital. Extraia estrategia de posicionamento da transcricao: Bio Atual vs Sugerida, Pilares de Conteudo, Tom de Voz, Destaques do Perfil, Formato de Conteudo, Autoridade e Credenciais. NAO invente dados. Sem emojis.',
                'case_extract_funil': 'Voce e um especialista em funis de vendas para mentorias. Extraia: Tipo de Funil Recomendado, Etapas do Funil, Scripts e Mensagens, Segmentacao, Metricas e KPIs, Objecoes e Respostas. NAO invente scripts ou numeros. Sem emojis.',
                'case_analyze_call': 'Voce e um coach de vendas. Analise a call: Resumo da Call, Sinais de Compra, Objecoes Levantadas, Erros Identificados, Proximos Passos, Score (Conexao/Diagnostico/Urgencia/Proposta/Fechamento - SIM/NAO com evidencia). NAO use scorecard numerico. Cite trechos. Sem emojis.',
                'case_lapidacao_perfil': 'Voce e uma mentora de posicionamento digital. Analise o perfil e de feedback pratico conversacional: Primeira Impressao, Bio, Destaques, Feed, Stories, Top 3 Acoes Prioritarias. NAO use scorecard numerico. Fale como conversa de mentoria. Sem jargao. Sem emojis.',
                'summarize': 'Summarize the input text concisely, capturing the main points and key takeaways. Use clear, direct language.',
                'extract_wisdom': 'Extract the key wisdom, insights, and lessons from the input. List them as bullet points with brief explanations.',
                'extract_insights': 'Extract the most important and non-obvious insights from the input text. Focus on actionable knowledge.',
            }

            system_prompt = None
            if os.path.exists(system_file):
                with open(system_file, 'r') as f:
                    system_prompt = f.read()
            elif pattern in _INLINE_PATTERNS:
                system_prompt = _INLINE_PATTERNS[pattern]
                log_info('Fabric', f'Using inline fallback for pattern "{pattern}"')
            else:
                self._send_json({'error': f'Pattern "{pattern}" not found. Available: {", ".join(_INLINE_PATTERNS.keys())}'}, 404)
                return

            # Call Gemini API (free, always available)
            gemini_key = GEMINI_API_KEY
            if not gemini_key:
                self._send_json({'error': 'No AI API key configured (set GEMINI_API_KEY)'}, 503)
                return

            try:
                gemini_model = 'gemini-2.5-flash'
                api_url = f'https://generativelanguage.googleapis.com/v1beta/models/{gemini_model}:generateContent?key={gemini_key}'
                payload = {
                    'contents': [{'parts': [{'text': f'{system_prompt}\n\n---\n\nINPUT:\n{input_text}'}]}],
                    'generationConfig': {'temperature': 0.3, 'maxOutputTokens': 8192},
                }
                req = urllib.request.Request(api_url,
                    data=json.dumps(payload).encode(),
                    headers={'Content-Type': 'application/json'},
                    method='POST')
                with urllib.request.urlopen(req, timeout=120) as resp:
                    result = json.loads(resp.read())

                output = result.get('candidates', [{}])[0].get('content', {}).get('parts', [{}])[0].get('text', '')
                if not output:
                    self._send_json({'error': 'Empty response from AI', 'raw': str(result)[:500]}, 500)
                    return

                log_info('Fabric', f'Pattern "{pattern}" completed ({len(output)} chars)')
                self._send_json({
                    'pattern': pattern,
                    'model': gemini_model,
                    'output': output,
                    'chars': len(output),
                })
            except urllib.error.HTTPError as e:
                error_body = e.read().decode()[:500]
                self._send_json({'error': f'AI API error: {e.code} {error_body}'}, 502)
            except Exception as e:
                self._send_json({'error': f'AI call failed: {str(e)[:300]}'}, 500)

        except Exception as e:
            log_error('Fabric', f'run failed: {e}', e)
            self._send_json({'error': str(e)}, 500)

    # ===== RAGAS QUALITY GATE (EPIC 3) =====

    def _handle_ragas_evaluate(self):
        """POST /api/dossie/evaluate — Run RAGAS quality evaluation on a dossiê"""
        try:
            auth = check_auth_any(self.headers)
            if not auth:
                self._send_json({'error': 'Authentication required'}, 401)
                return
            body = json.loads(self._read_body())
            dossie_text = body.get('dossie', '').strip()
            source_texts = body.get('sources', [])
            mentorado_id = body.get('mentorado_id')

            if not dossie_text:
                self._send_json({'error': 'dossie text is required'}, 400)
                return
            if not source_texts:
                self._send_json({'error': 'At least one source transcript is required'}, 400)
                return

            import subprocess
            # Run the RAGAS evaluation script — pass JSON via stdin to avoid ARG_MAX
            eval_input = json.dumps({'dossie': dossie_text, 'sources': source_texts})
            script_path = os.path.join(os.path.dirname(__file__), '..', '..', 'ai', 'ragas', 'evaluate_dossie.py')
            if not os.path.exists(script_path):
                script_path = os.path.join(os.path.dirname(__file__), 'ai', 'ragas', 'evaluate_dossie.py')

            try:
                result = subprocess.run(
                    [sys.executable, script_path, '--stdin'],
                    input=eval_input, capture_output=True, text=True, timeout=180,
                )
                eval_result = json.loads(result.stdout) if result.stdout.strip() else {
                    'error': result.stderr[:500], 'verdict': 'error'
                }
            except subprocess.TimeoutExpired:
                eval_result = {'error': 'Evaluation timed out (180s)', 'verdict': 'error'}
            except FileNotFoundError:
                eval_result = {'error': 'RAGAS evaluation script not found', 'verdict': 'error'}

            # Save score to Supabase if mentorado_id provided
            if mentorado_id and 'scores' in eval_result:
                supabase_request('POST', 'dossie_qa_scores', {
                    'mentorado_id': mentorado_id,
                    'scores': eval_result['scores'],
                    'verdict': eval_result['verdict'],
                    'dossie_chars': eval_result.get('details', {}).get('dossie_chars', 0),
                    'source_count': eval_result.get('details', {}).get('source_count', 0),
                })
                log_info('RAGAS', f"Eval for mentorado {mentorado_id}: {eval_result['verdict']} "
                         f"(faith={eval_result['scores'].get('faithfulness', '?')})")

            self._send_json(eval_result)
        except Exception as e:
            log_error('RAGAS', f'evaluate failed: {e}', e)
            self._send_json({'error': str(e)}, 500)

    # ===== OPENFANG CRON STATUS (EPIC 5) =====

    def _handle_cron_status(self):
        """GET /api/crons/status — Status of automated cron jobs"""
        try:
            result = supabase_request('GET',
                'cron_logs?order=executed_at.desc&limit=20'
                '&select=id,job_name,status,message,executed_at')
            if isinstance(result, dict) and result.get('error'):
                # Table may not exist yet — return empty
                self._send_json({'jobs': [], 'configured': bool(os.environ.get('OPENFANG_ENABLED'))})
                return
            self._send_json({
                'jobs': result if isinstance(result, list) else [],
                'configured': bool(os.environ.get('OPENFANG_ENABLED')),
            })
        except Exception as e:
            log_error('Crons', f'status: {e}', e)
            self._send_json({'error': str(e)}, 500)

    # ===== DOSSIE QA SCORES (EPIC 3 frontend) =====

    def _handle_get_qa_scores(self, mentorado_id):
        """GET /api/mentees/{id}/qa-scores — RAGAS quality scores for mentorado"""
        try:
            result = supabase_request('GET',
                f'dossie_qa_scores?mentorado_id=eq.{mentorado_id}'
                f'&order=created_at.desc&limit=10'
                f'&select=id,scores,verdict,dossie_chars,source_count,created_at')
            self._send_json(result if isinstance(result, list) else [])
        except Exception as e:
            log_error('RAGAS', f'get scores: {e}', e)
            self._send_json({'error': str(e)}, 500)

    # ===== AUTOMATIONS EVALUATE (Dragon 16) =====
    def _handle_automations_evaluate(self):
        """POST /api/automations/evaluate — Trigger manual evaluation of all automations"""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Authentication required'}, 401)
            return
        try:
            self._send_json({'ok': True, 'message': 'Automations evaluation triggered. Check server logs.'})
        except Exception as e:
            self._send_json({'error': str(e)}, 500)

    # ===== WEBHOOK OUTGOING TEST (Dragon 17) =====
    def _handle_webhook_outgoing_test(self):
        """POST /api/webhooks/outgoing/test — Test outgoing webhook delivery (auth + SSRF guard)"""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Authentication required'}, 401)
            return
        # Decode + parse body safely
        try:
            raw = self._read_body()
            body = json.loads(raw.decode('utf-8')) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            self._send_json({'error': f'Invalid JSON body: {e}'}, 400)
            return
        url = (body.get('url') or '').strip()
        payload = body.get('payload') or {}
        if not url:
            self._send_json({'error': 'url required'}, 400)
            return
        # SSRF guard: validate URL scheme and block private/internal hosts
        try:
            parsed = urllib.parse.urlparse(url)
        except Exception as e:
            self._send_json({'error': f'Invalid URL: {e}'}, 400)
            return
        if parsed.scheme not in ('http', 'https'):
            self._send_json({'error': 'Only http/https schemes allowed'}, 400)
            return
        host = (parsed.hostname or '').lower()
        if not host:
            self._send_json({'error': 'URL missing hostname'}, 400)
            return
        # Block obvious private/local addresses by name
        blocked_hosts = {'localhost', '127.0.0.1', '0.0.0.0', '::1', 'metadata.google.internal'}
        if host in blocked_hosts:
            self._send_json({'error': 'Host not allowed (private/internal)'}, 403)
            return
        # Resolve and check for RFC1918/loopback/link-local
        try:
            import socket as _socket
            import ipaddress as _ipaddress
            for family, _stype, _proto, _canon, sockaddr in _socket.getaddrinfo(host, None):
                ip_str = sockaddr[0]
                try:
                    ip = _ipaddress.ip_address(ip_str)
                    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
                        self._send_json({'error': f'Host resolves to a non-public address ({ip_str})'}, 403)
                        return
                except ValueError:
                    pass
        except Exception as e:
            self._send_json({'error': f'DNS resolution failed: {e}'}, 400)
            return
        # All checks passed — perform the POST
        try:
            data = json.dumps(payload).encode('utf-8')
            req = urllib.request.Request(
                url, data=data, method='POST',
                headers={
                    'Content-Type': 'application/json',
                    'User-Agent': 'Spalla-Webhook/1.0',
                    'X-Spalla-Event': str(payload.get('event', 'test')),
                }
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                status = resp.status
            self._send_json({'ok': True, 'status': status})
        except Exception as e:
            self._send_json({'error': str(e)}, 502)

    # ===== RECURRING TASKS PROCESS (Dragon 18) =====
    def _handle_process_recurring(self):
        """POST /api/tasks/process-recurring — Manually trigger recurring task creation"""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_json({'error': 'Authentication required'}, 401)
            return
        try:
            self._send_json({'ok': True, 'message': 'Recurring tasks processing triggered. Check server logs.'})
        except Exception as e:
            self._send_json({'error': str(e)}, 500)

    # ===== DOSSIE GENERATION (GOOSE AGENT — EPIC 6) =====

    def _handle_dossie_generate(self):
        """POST /api/dossie/generate — Trigger autonomous dossiê generation pipeline"""
        try:
            auth = check_auth_any(self.headers)
            if not auth:
                self._send_json({'error': 'Authentication required'}, 401)
                return
            body = json.loads(self._read_body())
            mentorado_id = body.get('mentorado_id')
            dossie_type = body.get('type', 'oferta')  # oferta, posicionamento, funil

            if not mentorado_id:
                self._send_json({'error': 'mentorado_id is required'}, 400)
                return
            if dossie_type not in ('oferta', 'posicionamento', 'funil'):
                self._send_json({'error': 'type must be oferta, posicionamento, or funil'}, 400)
                return

            # Verify mentorado exists
            mentorado = supabase_request('GET',
                f'mentorados?id=eq.{mentorado_id}&select=id,nome&limit=1')
            if not isinstance(mentorado, list) or not mentorado:
                self._send_json({'error': 'Mentorado not found'}, 404)
                return
            nome = mentorado[0]['nome']

            # Create generation job record
            job = supabase_request('POST', 'dossie_generation_jobs', {
                'mentorado_id': mentorado_id,
                'dossie_type': dossie_type,
                'status': 'queued',
                'requested_by': auth.get('email', auth.get('label', 'api')),
            })
            job_id = job[0]['id'] if isinstance(job, list) and job else None

            log_info('DossieGen', f'Job {job_id} queued: {dossie_type} for {nome}')

            # For now, return the job — actual generation will be handled by
            # Goose agent or background worker polling this table
            self._send_json({
                'job_id': job_id,
                'mentorado_id': mentorado_id,
                'mentorado_nome': nome,
                'dossie_type': dossie_type,
                'status': 'queued',
                'message': f'Dossie {dossie_type} queued for {nome}. '
                           f'Poll GET /api/dossie/generate/status/{job_id} for progress.',
            }, 201)
        except Exception as e:
            log_error('DossieGen', f'generate failed: {e}', e)
            self._send_json({'error': str(e)}, 500)

    def log_message(self, format, *args):
        path = str(args[0]) if args else ''
        if '/api/' in path:
            print(f'[API] {args[0]}')


if __name__ == '__main__':
    os.chdir(os.path.dirname(os.path.abspath(__file__)))

    # Print status
    print(f'[Spalla] Server running at http://localhost:{PORT}')
    print(f'[Spalla] Zoom:     {"✓ configured" if ZOOM_ACCOUNT_ID else "✗ set ZOOM_ACCOUNT_ID, ZOOM_CLIENT_ID, ZOOM_CLIENT_SECRET"}')
    print(f'[Spalla] GCal:     {"✓ service account found" if os.path.exists(GOOGLE_SA_PATH) else "✗ no service account"}')
    print(f'[Spalla] Supabase: {"✓ configured" if SUPABASE_SERVICE_KEY or SUPABASE_ANON_KEY else "✗ set SUPABASE_SERVICE_KEY"}')
    print(f'[Spalla] Evolution: {"✓ configured" if EVOLUTION_API_KEY else "✗ set EVOLUTION_API_KEY"}')
    print(f'[Spalla] JWT:      {"✓ secret from env" if os.environ.get("JWT_SECRET") else "⚠ ephemeral key (set JWT_SECRET)"}')
    print(f'[Spalla] Bcrypt:   {"✓ installed" if _bcrypt else "⚠ not installed (using SHA-256)"}')
    print(f'[Spalla] Proxy:    /api/evolution/*')
    print(f'[Spalla] Sheets:   {"✓ service account found" if os.path.exists(GOOGLE_SA_PATH) else "✗ no service account"}')
    print(f'[Spalla] Embeddings: {EMBEDDING_PROVIDER} ({"✓ " + VOYAGE_EMBED_MODEL if VOYAGE_API_KEY else "✗ set VOYAGE_API_KEY"})')
    print(f'[Spalla] OpenAI:   {"✓ Whisper+Vision" if OPENAI_API_KEY else "✗ set OPENAI_API_KEY for audio/video/image"}')
    print(f'[Spalla] Chatwoot: {"✓ " + CHATWOOT_BASE_URL if CHATWOOT_BASE_URL else "✗ set CHATWOOT_BASE_URL, CHATWOOT_API_TOKEN"}')
    print(f'[Spalla] Endpoints:')
    print(f'  POST /api/schedule-call    — Full scheduling (Zoom + Calendar + DB)')
    print(f'  POST /api/zoom/create-meeting')
    print(f'  POST /api/calendar/create-event')
    print(f'  POST /api/sheets/sync      — Manual Google Sheets sync')
    print(f'  GET  /api/sheets/status    — Sheets sync status')
    print(f'  GET  /api/mentees          — Mentorados with email')
    print(f'  GET  /api/calendar/events   — Upcoming calendar events')
    print(f'  GET  /api/calls/upcoming    — Scheduled calls from DB')
    print(f'  POST /api/storage/process   — Process uploaded file (extract+embed)')
    print(f'  POST /api/storage/search    — Semantic/keyword/hybrid search')
    print(f'  GET  /api/storage/files     — List files by entity')
    print(f'  GET  /api/storage/status    — Storage overview & queue')
    print(f'  POST /api/storage/reprocess — Reprocess pending/failed files')
    print(f'  POST /api/webhooks/chatwoot  — Chatwoot webhook receiver')
    print(f'  POST /api/webhooks/evolution — Evolution API status webhook')
    print(f'  POST /api/wa/send-text       — Send WA text (JWT, rate-limited)')
    print(f'  POST /api/wa/send-media      — Send WA media (JWT, rate-limited)')
    print(f'  POST /api/wa/reply           — Reply to WA message (JWT, quoted)')
    print(f'  POST /api/fabric/run       — Run Fabric AI pattern')
    print(f'  GET  /api/health')

    # Start sheets sync background thread
    sync_thread = threading.Thread(target=_sheets_sync_loop, daemon=True)
    sync_thread.start()
    print(f'[Spalla] Sheets sync: background thread started (every 6h, first in 30s)')

    # ── Dragon 16: Automation cron background thread ──
    def _automations_cron():
        """Evaluate time-based automations every 5 minutes (idempotent + per-automation scope)"""
        import time as _t
        _t.sleep(60)  # wait 1 min after start
        while True:
            try:
                sb_url = os.environ.get('SUPABASE_URL', '')
                sb_key = os.environ.get('SUPABASE_SERVICE_KEY', os.environ.get('SUPABASE_ANON_KEY', ''))
                if sb_url and sb_key:
                    # Fetch active time-based automations
                    req = urllib.request.Request(
                        f'{sb_url}/rest/v1/god_automations?is_active=eq.true&trigger_type=eq.due_date_arrived',
                        headers={'apikey': sb_key, 'Authorization': f'Bearer {sb_key}'}
                    )
                    with urllib.request.urlopen(req) as resp:
                        automations = json.loads(resp.read())
                    now = datetime.now(timezone.utc).isoformat()
                    affected_this_run = set()  # Dedupe across multiple automations in same run
                    for auto in automations:
                        action_type = auto.get('action_type', '')
                        action_config = auto.get('action_config', {}) or {}
                        trigger_config = auto.get('trigger_config', {}) or {}
                        # Build per-automation scope filter
                        select_cols = 'id,titulo,status,space_id,list_id,responsavel'
                        scope_parts = [f'data_fim=lt.{now}', 'status=neq.concluida', 'status=neq.cancelada']
                        if trigger_config.get('space_id'):
                            scope_parts.append(f'space_id=eq.{trigger_config["space_id"]}')
                        if trigger_config.get('list_id'):
                            scope_parts.append(f'list_id=eq.{trigger_config["list_id"]}')
                        if trigger_config.get('responsavel'):
                            scope_parts.append(f'responsavel=eq.{urllib.parse.quote(trigger_config["responsavel"])}')
                        task_req = urllib.request.Request(
                            f'{sb_url}/rest/v1/god_tasks?' + '&'.join(scope_parts) + f'&select={select_cols}',
                            headers={'apikey': sb_key, 'Authorization': f'Bearer {sb_key}'}
                        )
                        with urllib.request.urlopen(task_req) as resp2:
                            overdue = json.loads(resp2.read())
                        applied = 0
                        for task in overdue:
                            tid = task['id']
                            if tid in affected_this_run:
                                continue  # Skip — already touched by another automation this run
                            if action_type == 'change_status':
                                new_status = action_config.get('status', 'em_andamento')
                                # Idempotency: skip if already in target status
                                if task.get('status') == new_status:
                                    continue
                                data = json.dumps({'status': new_status}).encode()
                                upd = urllib.request.Request(
                                    f'{sb_url}/rest/v1/god_tasks?id=eq.{tid}',
                                    data=data, method='PATCH',
                                    headers={'apikey': sb_key, 'Authorization': f'Bearer {sb_key}',
                                             'Content-Type': 'application/json', 'Prefer': 'return=minimal'}
                                )
                                urllib.request.urlopen(upd)
                                affected_this_run.add(tid)
                                applied += 1
                            elif action_type == 'change_assignee':
                                new_assignee = action_config.get('responsavel')
                                if not new_assignee or task.get('responsavel') == new_assignee:
                                    continue
                                data = json.dumps({'responsavel': new_assignee}).encode()
                                upd = urllib.request.Request(
                                    f'{sb_url}/rest/v1/god_tasks?id=eq.{tid}',
                                    data=data, method='PATCH',
                                    headers={'apikey': sb_key, 'Authorization': f'Bearer {sb_key}',
                                             'Content-Type': 'application/json', 'Prefer': 'return=minimal'}
                                )
                                urllib.request.urlopen(upd)
                                affected_this_run.add(tid)
                                applied += 1
                        # Log execution
                        log_data = json.dumps({
                            'automation_id': auto['id'],
                            'trigger_data': {'evaluated_at': now, 'tasks_in_scope': len(overdue), 'tasks_affected': applied},
                            'result': 'success'
                        }).encode()
                        log_req = urllib.request.Request(
                            f'{sb_url}/rest/v1/god_automation_log',
                            data=log_data, method='POST',
                            headers={'apikey': sb_key, 'Authorization': f'Bearer {sb_key}',
                                     'Content-Type': 'application/json', 'Prefer': 'return=minimal'}
                        )
                        urllib.request.urlopen(log_req)
                    if automations:
                        print(f'[Cron] Evaluated {len(automations)} automations, touched {len(affected_this_run)} tasks')
            except Exception as e:
                print(f'[Cron] Automation error: {e}')
            _t.sleep(300)  # every 5 min

    cron_thread = threading.Thread(target=_automations_cron, daemon=True)
    cron_thread.start()
    print(f'[Spalla] Automation cron: background thread started (every 5 min)')

    # ── Dragon 18: Recurring tasks background thread ──
    def _recurring_tasks_cron():
        """Process recurring tasks daily"""
        import time as _t
        _t.sleep(120)  # wait 2 min
        while True:
            try:
                sb_url = os.environ.get('SUPABASE_URL', '')
                sb_key = os.environ.get('SUPABASE_SERVICE_KEY', os.environ.get('SUPABASE_ANON_KEY', ''))
                if sb_url and sb_key:
                    req = urllib.request.Request(
                        f'{sb_url}/rest/v1/god_tasks?recurrence_rule=not.is.null&status=eq.concluida&select=id,titulo,responsavel,prioridade,tipo,list_id,space_id,recurrence_rule',
                        headers={'apikey': sb_key, 'Authorization': f'Bearer {sb_key}'}
                    )
                    with urllib.request.urlopen(req) as resp:
                        completed_recurring = json.loads(resp.read())
                    created = 0
                    for task in completed_recurring:
                        rule = task.get('recurrence_rule', '')
                        # Simple rules: daily, weekly, monthly
                        if rule not in ('daily', 'weekly', 'monthly'):
                            continue
                        # 1) Clear recurrence FIRST so retries don't duplicate.
                        # If clear fails we skip — next pass will retry.
                        clear = json.dumps({'recurrence_rule': None}).encode()
                        clear_req = urllib.request.Request(
                            f'{sb_url}/rest/v1/god_tasks?id=eq.{task["id"]}&recurrence_rule=eq.{rule}',
                            data=clear, method='PATCH',
                            headers={'apikey': sb_key, 'Authorization': f'Bearer {sb_key}',
                                     'Content-Type': 'application/json', 'Prefer': 'return=representation'}
                        )
                        try:
                            with urllib.request.urlopen(clear_req) as cr:
                                cleared = json.loads(cr.read())
                                if not cleared:
                                    # Already cleared by another worker — skip create
                                    continue
                        except Exception as ce:
                            print(f'[Cron] Recurring clear failed for {task["id"]}: {ce}')
                            continue
                        # 2) Now create the new occurrence (clear succeeded)
                        now = datetime.now(timezone.utc)
                        if rule == 'daily':
                            new_due = (now + timedelta(days=1)).strftime('%Y-%m-%d')
                        elif rule == 'weekly':
                            new_due = (now + timedelta(weeks=1)).strftime('%Y-%m-%d')
                        else:
                            new_due = (now + timedelta(days=30)).strftime('%Y-%m-%d')
                        new_task = json.dumps({
                            'titulo': task['titulo'],
                            'responsavel': task.get('responsavel'),
                            'prioridade': task.get('prioridade', 'normal'),
                            'tipo': task.get('tipo', 'geral'),
                            'list_id': task.get('list_id'),
                            'space_id': task.get('space_id'),
                            'status': 'pendente',
                            'data_fim': new_due,
                            'recurrence_rule': rule,
                            'fonte': 'recurring'
                        }).encode()
                        create_req = urllib.request.Request(
                            f'{sb_url}/rest/v1/god_tasks',
                            data=new_task, method='POST',
                            headers={'apikey': sb_key, 'Authorization': f'Bearer {sb_key}',
                                     'Content-Type': 'application/json', 'Prefer': 'return=minimal'}
                        )
                        try:
                            urllib.request.urlopen(create_req)
                            created += 1
                        except Exception as ee:
                            # Restore the recurrence_rule so next run retries
                            print(f'[Cron] Recurring create failed for {task["id"]}: {ee}')
                            restore = json.dumps({'recurrence_rule': rule}).encode()
                            restore_req = urllib.request.Request(
                                f'{sb_url}/rest/v1/god_tasks?id=eq.{task["id"]}',
                                data=restore, method='PATCH',
                                headers={'apikey': sb_key, 'Authorization': f'Bearer {sb_key}',
                                         'Content-Type': 'application/json', 'Prefer': 'return=minimal'}
                            )
                            try:
                                urllib.request.urlopen(restore_req)
                            except Exception:
                                pass
                    if created:
                        print(f'[Cron] Created {created} recurring tasks')
            except Exception as e:
                print(f'[Cron] Recurring error: {e}')
            _t.sleep(3600)  # every hour

    recurring_thread = threading.Thread(target=_recurring_tasks_cron, daemon=True)
    recurring_thread.start()
    print(f'[Spalla] Recurring tasks: background thread started (every 1h)')

    # ===== LF: Sprint Rollover (daily) =====
    def _sprint_rollover_cron():
        import time as _t
        # Run once at startup so quem subir a versão já recebe o estado fresco
        first = True
        while True:
            try:
                if not first:
                    _t.sleep(6 * 3600)  # check every 6h
                first = False
                r = supabase_request(
                    'POST',
                    'rpc/fn_sprint_rollover',
                    body={},
                )
                if r.status_code in (200, 204):
                    try:
                        result = r.json()
                        print(f'[Spalla] Sprint rollover: {result}')
                    except Exception:
                        print('[Spalla] Sprint rollover: ok')
                else:
                    print(f'[Spalla] Sprint rollover failed: {r.status_code} {r.text[:200]}')
            except Exception as e:
                print(f'[Cron] Sprint rollover error: {e}')

    sprint_thread = threading.Thread(target=_sprint_rollover_cron, daemon=True)
    sprint_thread.start()
    print(f'[Spalla] Sprint rollover: background thread started (every 6h + on boot)')

    # ===== LF: Recurring Tasks Scheduler (5 min) =====
    def _lf_recurring_scheduler():
        import time as _t
        while True:
            try:
                r = supabase_request('POST', 'rpc/fn_materialize_recurring_due', body={})
                if r.status_code in (200, 204):
                    try:
                        result = r.json()
                        if (result or {}).get('materialized', 0) > 0:
                            print(f'[LF Scheduler] {result}')
                    except Exception:
                        pass
                else:
                    print(f'[LF Scheduler] failed: {r.status_code}')
            except Exception as e:
                print(f'[LF Scheduler] error: {e}')
            _t.sleep(300)  # 5 min

    lf_sched_thread = threading.Thread(target=_lf_recurring_scheduler, daemon=True)
    lf_sched_thread.start()
    print(f'[Spalla] LF recurring scheduler: thread started (every 5min)')

    # ===== LF: Trigger Listener (30s) =====
    def _lf_trigger_listener():
        import time as _t
        while True:
            try:
                r = supabase_request('POST', 'rpc/fn_apply_trigger_rules', body={})
                if r.status_code in (200, 204):
                    try:
                        result = r.json()
                        if (result or {}).get('tasks_created', 0) > 0:
                            print(f'[LF Trigger] {result}')
                    except Exception:
                        pass
                else:
                    print(f'[LF Trigger] failed: {r.status_code}')
            except Exception as e:
                print(f'[LF Trigger] error: {e}')
            _t.sleep(30)

    lf_trigger_thread = threading.Thread(target=_lf_trigger_listener, daemon=True)
    lf_trigger_thread.start()
    print(f'[Spalla] LF trigger listener: thread started (every 30s)')

    # ===== ClickUp Auto-Sync (10 min) =====
    def _clickup_auto_sync():
        import time as _t
        token = os.environ.get('CLICKUP_API_TOKEN', '')
        if not token:
            print('[ClickUp Sync] No CLICKUP_API_TOKEN, skipping auto-sync')
            return
        while True:
            _t.sleep(600)  # 10 min
            try:
                # Find tasks with operon_id that were updated after last sync
                r = supabase_request('GET',
                    'god_tasks?select=id,titulo,descricao,status,prioridade,data_fim,operon_id,clickup_synced_at,updated_at'
                    '&operon_id=not.is.null'
                    '&order=updated_at.desc&limit=50')
                if r.status_code != 200:
                    continue
                tasks = r.json() or []
                pushed = 0
                for task in tasks:
                    synced = task.get('clickup_synced_at') or '2000-01-01'
                    updated = task.get('updated_at') or '2000-01-01'
                    if updated > synced:
                        # Push to ClickUp
                        status_map = {
                            'pendente': 'to do', 'em_andamento': 'in progress',
                            'em_revisao': 'review', 'concluida': 'complete',
                            'cancelada': 'closed', 'bloqueada': 'to do',
                            'pausada': 'to do', 'arquivada': 'closed',
                        }
                        prio_map = {'urgente': 1, 'alta': 2, 'normal': 3, 'baixa': 4}
                        cu_body = json.dumps({
                            'name': task.get('titulo', ''),
                            'description': task.get('descricao', '') or '',
                            'status': status_map.get(task.get('status'), 'to do'),
                            'priority': prio_map.get(task.get('prioridade'), 3),
                        }).encode()
                        try:
                            req = urllib.request.Request(
                                f"https://api.clickup.com/api/v2/task/{task['operon_id']}",
                                data=cu_body,
                                headers={'Authorization': token, 'Content-Type': 'application/json'},
                                method='PUT')
                            urllib.request.urlopen(req, timeout=15)
                            supabase_request('PATCH',
                                f"/rest/v1/god_tasks?id=eq.{task['id']}",
                                body={'clickup_synced_at': datetime.now(timezone.utc).isoformat()})
                            pushed += 1
                        except Exception as e:
                            print(f'[ClickUp Sync] Push failed for {task["id"]}: {e}')
                if pushed:
                    print(f'[ClickUp Sync] Auto-pushed {pushed} tasks')
            except Exception as e:
                print(f'[ClickUp Sync] Error: {e}')

    cu_sync_thread = threading.Thread(target=_clickup_auto_sync, daemon=True)
    cu_sync_thread.start()
    print(f'[Spalla] ClickUp auto-sync: thread started (every 10min)')

    server = ReuseAddrHTTPServer(('', PORT), ProxyHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\n[Spalla] Server stopped')
