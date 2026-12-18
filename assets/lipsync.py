# Lipsync 3 automático (Duck 2.10.0) — chamado pelo tools/lipsync.js via ajudante.
# Usa (docs/lipsync-higgsfield.md tem tudo o que já foi aprendido):
# o modelo `sync_so` ("Sync Lipsync 3") do Higgsfield, pela conexão oficial do
# Higgsfield para programas (servidor MCP https://mcp.higgsfield.ai/mcp), com a
# conta e os créditos do usuário. A API REST pública do Higgsfield NÃO tem lipsync.
#
#   python lipsync.py login           abre o navegador para entrar no Higgsfield (uma vez)
#   python lipsync.py status          diz se já está conectado
#   python lipsync.py <job.json>      faz o lipsync dos pares do job
#
# Login: OAuth com PKCE, cadastro automático do Duck como programa e retorno
# para http://127.0.0.1:53682/callback. O token fica em %APPDATA%\Duck\higgsfield.json
# (só neste PC; desde 20/10/2026 cifrado pelo Windows, ver login_cifrado.py). Nada de senha passa pelo Duck.
#
# job.json: ffmpeg, fps ("ticks/frame"), progress, result, out_dir, work_dir, sync_mode,
#   blocks: [{index, name, pieces: [{src, inSec, frames, audios: [{src, inSec, dur, offset}]}]}]
#   (bloco = trechos de vídeo colados, de 3 a 14,5 s — o Sync Lipsync 3 aceita de 3 a 15 s)
# progress: "etapa|número|texto"   (preparando, enviando, gerando, baixando, fim, erro)
# result:   {blocks: [{index, ok, file, error}]}
import base64
import glob
import hashlib
import http.server
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser

MCP = "https://mcp.higgsfield.ai/mcp"
AUTH = "https://mcp.higgsfield.ai/oauth2"
PORT = 53682
REDIRECT = f"http://127.0.0.1:{PORT}/callback"
UA = "curl/8.4.0"  # o Cloudflare do Higgsfield barra o User-Agent padrão do Python
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
TOKEN_FILE = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "Duck", "higgsfield.json")
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")

import requests  # noqa: E402  (venv do Duck)


# ---------------- login ----------------
# 20/10/2026: o login fica CIFRADO pelo Windows (assets\login_cifrado.py); o arquivo antigo em texto é lido e
# regravado cifrado na 1ª vez (com cópia de segurança), sem precisar conectar de novo.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import login_cifrado  # noqa: E402


def load_token():
    return login_cifrado.ler(TOKEN_FILE)


def save_token(tok):
    tok["saved_at"] = time.time()
    login_cifrado.gravar(TOKEN_FILE, tok)


def register():
    r = requests.post(f"{AUTH}/register", headers={"User-Agent": UA}, json={
        "client_name": "Duck (Premiere)", "redirect_uris": [REDIRECT],
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
        "token_endpoint_auth_method": "none", "scope": "openid email offline_access"}, timeout=30)
    r.raise_for_status()
    return r.json()["client_id"]


def login():
    client_id = register()
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    got = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if q.get("state", [""])[0] == state:
                got["code"] = q.get("code", [""])[0]
                got["error"] = q.get("error", [""])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            msg = "Pronto! O Duck está conectado ao Higgsfield. Pode fechar esta aba." if got.get("code") else "Não deu certo. Tente de novo pelo Duck."
            self.wfile.write(f"<html><body style='font-family:sans-serif;background:#1b1c1c;color:#eee;padding:40px'><h2>{msg}</h2></body></html>".encode())

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", PORT), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"{AUTH}/authorize?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT,
        "scope": "openid email offline_access", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256", "resource": MCP})
    webbrowser.open(url)
    end = time.time() + 300
    while time.time() < end and "code" not in got:
        time.sleep(0.3)
    srv.shutdown()
    if not got.get("code"):
        raise RuntimeError("o login no Higgsfield não foi concluído" + (f" ({got['error']})" if got.get("error") else ""))
    r = requests.post(f"{AUTH}/token", headers={"User-Agent": UA}, data={
        "grant_type": "authorization_code", "code": got["code"], "redirect_uri": REDIRECT,
        "client_id": client_id, "code_verifier": verifier, "resource": MCP}, timeout=30)
    r.raise_for_status()
    tok = r.json()
    tok["client_id"] = client_id
    save_token(tok)
    return tok


_TRAVA = threading.Lock()


def _fresco(tok):
    # 15/10: renova com 10 min de folga (antes 2 min: o token vencia no meio da espera dos blocos)
    return bool(tok.get("access_token")) and time.time() - tok.get("saved_at", 0) < max(60, int(tok.get("expires_in", 3600)) - 600)


def access_token(forcar=False, usado=None):
    """token válido. forcar=True (o Higgsfield deu 401): renova — a não ser que outro já tenha renovado depois do token `usado`."""
    tok = load_token()
    if not tok:
        raise RuntimeError("o Duck ainda não está conectado ao Higgsfield (Duck Manager › aba Conexões › Conectar)")
    if not forcar and _fresco(tok):
        return tok["access_token"]
    # 14/12: uma renovação por vez (neste programa e entre programas); dentro da trava relê: outro pode ter acabado de renovar
    with _TRAVA, login_cifrado.TravaEntreProgramas(TOKEN_FILE):
        tok = load_token()
        if not tok:
            raise RuntimeError("o Duck ainda não está conectado ao Higgsfield (Duck Manager › aba Conexões › Conectar)")
        if forcar and usado and tok.get("access_token") and tok["access_token"] != usado:
            return tok["access_token"]
        if not forcar and _fresco(tok):
            return tok["access_token"]
        if tok.get("refresh_token"):
            try:
                r = requests.post(f"{AUTH}/token", headers={"User-Agent": UA}, data={
                    "grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
                    "client_id": tok["client_id"], "resource": MCP}, timeout=30)
            except (requests.ConnectionError, requests.Timeout):
                r = None
            if r is not None and r.ok:
                new = r.json()
                new["client_id"] = tok["client_id"]
                new.setdefault("refresh_token", tok["refresh_token"])
                save_token(new)
                return new["access_token"]
            # 30/10 (revisão de dinheiro): um programa antigo (sem a trava) pode ter renovado agora e invalidado este
            # refresh_token. Relê o login: se o token mudou, segue com ele (igual ao heygen.py).
            de_novo = load_token()
            if de_novo and de_novo.get("access_token") and de_novo["access_token"] != tok.get("access_token"):
                return de_novo["access_token"]
            if r is None:
                raise RuntimeError("sem internet para renovar o acesso ao Higgsfield (tente de novo em instantes)")
            if r.status_code == 429 or r.status_code >= 500:   # 14/12: servidor deles com problema não é login vencido
                raise RuntimeError(f"o Higgsfield não conseguiu renovar o acesso agora ({r.status_code}): tente de novo em instantes")
    raise RuntimeError("a conexão com o Higgsfield expirou: conecte de novo (Duck Manager › aba Conexões › Conectar)")


# ---------------- MCP ----------------
# 30/10 (revisão de dinheiro): ferramentas do Higgsfield que CRIAM trabalho pago = 1 tentativa só (nunca repetir sozinho).
# Antes só o que começava com "generate" era tratado assim: o upscale do clique direito (upscale_image / upscale_video,
# rightclick\acoes.py) caía nas 3 tentativas em 502/503/504 e podia cobrar até 3 upscales (visto com servidor de mentira
# 504, 504, 200). Mesma ideia da lista GERAM do aistudio\magnific.py. Nomes do catálogo de ferramentas do MCP do Higgsfield.
COBRAM = {"upscale_image", "upscale_video", "remove_background", "outpaint_image", "reframe", "motion_control",
          "voice_change", "dubbing", "execute_preset", "create_voice", "create_voice_from_confirmed_audio",
          "build_ai_influencer", "shorts_studio_create", "video_analysis_create", "virality_predictor"}


def cobra(nome):
    """esta ferramenta cria um trabalho pago? (generate_*, *_generate*, upscale…)"""
    return nome.startswith("generate") or "_generate" in nome or nome in COBRAM


class Mcp:
    def __init__(self):
        self.token = access_token()
        self.session = None
        self.n = 0
        self.renovando = False
        self.iniciar()

    def iniciar(self):
        res = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": "duck-premiere", "version": "2.10"}})
        self.notify("notifications/initialized")
        self.server = res

    def renovar(self):
        """15/10: token vencido (401) ou sessão perdida (404): pega token novo e abre outra sessão."""
        self.renovando = True
        try:
            self.token = access_token(forcar=True, usado=self.token)
            self.session = None
            self.iniciar()
        finally:
            self.renovando = False

    def _post(self, body, tries=1, renovou=False):
        # tries > 1: o servidor do Higgsfield às vezes devolve 502/503/504 (visto em
        # 09/10/2026: "504 Gateway Timeout"). Tenta de novo sozinho — MENOS no pedido que
        # gera o vídeo (tries=1): repetir aquele poderia cobrar duas vezes.
        h = {"Authorization": f"Bearer {self.token}", "User-Agent": UA, "Content-Type": "application/json",
             "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}
        if self.session:
            h["Mcp-Session-Id"] = self.session
        for k in range(tries):
            ultima = k == tries - 1
            try:
                r = requests.post(MCP, headers=h, json=body, timeout=300)
            except (requests.ConnectionError, requests.Timeout):
                if ultima:
                    raise RuntimeError("o Higgsfield não respondeu (internet ou servidor deles fora do ar)")
                time.sleep(6 * (k + 1))
                continue
            if r.status_code in (502, 503, 504) and not ultima:
                time.sleep(6 * (k + 1))
                continue
            break
        # 401 = token vencido, 404 com sessão = sessão expirou: o pedido NÃO foi processado,
        # então renova e repete uma vez (vale até para o generate: não cobra duas vezes)
        if (r.status_code == 401 or (r.status_code == 404 and self.session)) and not renovou and not self.renovando:
            try:
                self.renovar()
            except Exception:  # noqa: BLE001
                pass
            else:
                return self._post(body, tries, renovou=True)
        if r.status_code == 401:
            raise RuntimeError("o Higgsfield recusou a conexão: conecte de novo (Duck Manager › aba Conexões › Conectar)")
        # revisão 19/10: qualquer 5xx (não só 502-504) = "falhou (" → no pedido que gera vira o aviso "PODE ter sido criado";
        # 4xx = o Higgsfield recusou (nada foi feito). Antes um 500 saía como HTTPError cru, sem o aviso.
        if r.status_code >= 500:
            raise RuntimeError(f"o servidor do Higgsfield falhou ({r.status_code}). Antes de tentar de novo, veja no site deles se este trecho já foi gerado ou cobrado.")
        if r.status_code >= 400:
            raise RuntimeError(f"o Higgsfield recusou o pedido ({r.status_code}): {r.text[:200]}")
        self.session = r.headers.get("Mcp-Session-Id", self.session)
        return r

    def notify(self, method):
        self._post({"jsonrpc": "2.0", "method": method})

    def rpc(self, method, params):
        self.n += 1
        meu = self.n   # renovar() no meio faz outros pedidos (initialize) e muda self.n
        gera = method == "tools/call" and cobra(str((params or {}).get("name", "")))
        try:
            r = self._post({"jsonrpc": "2.0", "id": meu, "method": method, "params": params}, tries=1 if gera else 3)
        except RuntimeError as e:
            # revisão 19/10: caiu no MEIO de um pedido que gera (sem resposta / 5xx): ele PODE ter sido criado e cobrado.
            # Quem chama não deve tentar de novo sozinho (ex.: Print IA ia direto para os créditos) — "PODE ter sido criado"
            # é a marca disso.
            if gera and ("não respondeu" in str(e) or "falhou (" in str(e)):
                raise RuntimeError(f"{e} — o pedido PODE ter sido criado (e cobrado): confira no site do Higgsfield antes de tentar de novo") from e
            raise
        if "text/event-stream" in r.headers.get("Content-Type", ""):
            msg = None
            # sem "charset" no cabeçalho o requests lê como latin-1 e estraga os acentos ("rÃ¡pido"): ler como UTF-8
            for line in r.content.decode("utf-8", "replace").splitlines():
                if line.startswith("data:"):
                    try:
                        d = json.loads(line[5:].strip())
                    except ValueError:
                        continue
                    if d.get("id") == meu:
                        msg = d
            if msg is None:
                raise RuntimeError("resposta vazia do Higgsfield")
        else:
            msg = r.json()
        if "error" in msg:
            raise RuntimeError(f"Higgsfield: {msg['error'].get('message', msg['error'])}")
        return msg.get("result", {})

    def call(self, name, args):
        res = self.rpc("tools/call", {"name": name, "arguments": args})
        data = res.get("structuredContent")
        if data is None:
            texts = [c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"]
            raw = "\n".join(texts)
            try:
                data = json.loads(raw[raw.index("{"):]) if "{" in raw else {"text": raw}
            except ValueError:
                data = {"text": raw}
        if res.get("isError"):
            raise RuntimeError(f"Higgsfield ({name}): {json.dumps(data, ensure_ascii=False)[:300]}")
        return data


def find_all(obj, key):
    """todos os valores de `key` em qualquer nível do JSON"""
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == key:
                out.append(v)
            out += find_all(v, key)
    elif isinstance(obj, list):
        for v in obj:
            out += find_all(v, key)
    return out


def gerar_sem_preset(mcp, ferramenta, params):
    """cria o pedido (generate_video/generate_image). 30/10 (revisão de dinheiro): o Higgsfield às vezes responde SEM criar
    nada, só sugerindo um preset (notice "preset_recommendation", visto no Wan, ver assets\\wan.py Higgs.gerar). Recusa o
    preset e manda o pedido literal UMA vez. Antes o Print IA/Estender liam o id do preset (UUID) como se fosse o pedido."""
    g = mcp.call(ferramenta, {"params": params})
    rec = g.get("notice") if isinstance(g, dict) else None
    if isinstance(rec, dict) and rec.get("type") == "preset_recommendation":
        dec = ((rec.get("data") or {}).get("retry_literal_with") or {}).get("declined_preset_id")
        g = mcp.call(ferramenta, {"params": dict(params, declined_preset_id=dec)})
    return g


# ---------------- arquivos ----------------
def find_ffmpeg(given):
    if given and os.path.exists(given):
        return given
    found = shutil.which("ffmpeg")
    if found:
        return found
    duck = os.path.join(os.environ.get("LOCALAPPDATA", ""), "DuckBase", "ffmpeg", "bin", "ffmpeg.exe")   # 24/11/2026: o da base do Duck (o Duck Manager instala)
    if os.path.exists(duck):
        return duck
    base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages")
    hits = glob.glob(os.path.join(base, "*FFmpeg*", "**", "ffmpeg.exe"), recursive=True)
    hits += glob.glob(os.path.join(os.environ.get("LOCALAPPDATA", ""), "UniversalMediaDownloader", "engines", "ffmpeg", "**", "ffmpeg.exe"), recursive=True)   # o do Duck Downloader
    return hits[0] if hits else None


def run(cmd):
    p = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    if p.returncode != 0:
        tail = p.stderr.decode("utf-8", "replace").strip().splitlines()[-3:]
        raise RuntimeError("ffmpeg: " + " / ".join(tail))


def fps_value(fps):
    a, _, b = str(fps).partition("/")
    return float(a) / float(b) if b else float(a)


def speed_of(x):
    """velocidade do clipe na timeline (1 = normal). O Duck manda só valores positivos."""
    try:
        s = float(x.get("speed") or 1)
    except (TypeError, ValueError):
        s = 1.0
    return s if s > 0.01 else 1.0


def atempo(s):
    """filtro que acelera/desacelera o áudio como o clipe da timeline (vazio se for 100%)"""
    if abs(s - 1) < 0.001:
        return ""
    parts = []
    while s < 0.5:          # o atempo do ffmpeg só vai até 0,5 por vez
        parts.append("atempo=0.5")
        s /= 0.5
    parts.append(f"atempo={s:.6f}")
    return ",".join(parts) + ","


def audio_envelope(ffmpeg, piece, dur):
    """DESENHO DO VOLUME do som do trecho (revisão 19/10): a retomada do Wan/HeyGen reconhecia um trecho já pago só pelo
    TEMPO do áudio; trocando a locução (ex.: Troca de Termos) com o mesmo tempo, trazia o vídeo velho falando as palavras
    antigas. Uma impressão digital exata seria frágil (o Premiere pode exportar o mesmo som com micro-diferenças → pagaria
    de novo); o volume a cada 50 ms aguenta isso e muda quando as palavras mudam. Lista vazia se não der."""
    if not piece.get("audios"):
        return []
    cmd = [ffmpeg, "-v", "error"]
    for a in piece["audios"]:
        cmd += ["-ss", f"{a['inSec']:.6f}", "-t", f"{a['dur'] * speed_of(a):.6f}", "-i", a["src"]]
    parts, labels = [], []
    for i, a in enumerate(piece["audios"]):
        ms = max(0, int(round(a["offset"] * 1000)))
        parts.append(f"[{i}:a]{atempo(speed_of(a))}aresample=8000,aformat=channel_layouts=mono,adelay={ms}|{ms}[a{i}]")
        labels.append(f"[a{i}]")
    mix = "".join(labels) + (f"amix=inputs={len(labels)}:normalize=0" if len(labels) > 1 else "anull")
    graph = ";".join(parts + [mix + f",apad,atrim=0:{dur:.6f}[out]"])
    try:
        r = subprocess.run(cmd + ["-filter_complex", graph, "-map", "[out]", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                           capture_output=True, timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0 or not r.stdout:
            return []
        import array
        s = array.array("h"); s.frombytes(r.stdout[: len(r.stdout) // 2 * 2])
        out, n = [], 400   # 50 ms
        for k in range(0, len(s), n):
            bloco = s[k:k + n]
            out.append(round(math.sqrt(sum(x * x for x in bloco) / max(1, len(bloco))), 1))
        return out
    except Exception:  # noqa: BLE001
        return []


def mesmo_som(a, b):
    """o volume de dois trechos "bate"? (correlação ≥ 0,9 e mesmo tamanho; silêncio com silêncio também bate)"""
    if not a or not b:
        return True   # sem como comparar (ex.: estado antigo): fica como antes
    if abs(len(a) - len(b)) > 2:
        return False
    n = min(len(a), len(b))
    a, b = a[:n], b[:n]
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a); vb = sum((x - mb) ** 2 for x in b)
    if va < 1e-6 or vb < 1e-6:   # volume reto (silêncio, tom contínuo): compara o nível
        return abs(ma - mb) <= 0.1 * max(ma, mb, 1.0)
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb) >= 0.9


def chave_estado(estado, base, env):
    """chave do trecho no estado da retomada: a assinatura (tempo, modelo, quadro…) + o som tem que bater. Som diferente
    com a mesma assinatura = pedido NOVO (base#2, base#3…), que não reaproveita o vídeo velho."""
    for k in [base] + [f"{base}#{i}" for i in range(2, 50)]:
        e = estado.get(k)
        if e is None:
            return k
        if mesmo_som(env, e.get("env") or []):
            return k
    return f"{base}#50"

def piece_audio(ffmpeg, piece, dur, out):
    """áudio de um trecho: os áudios que tocam em cima dele, cada um no seu lugar, com o tamanho exato"""
    cmd = [ffmpeg, "-y", "-v", "error"]
    for a in piece["audios"]:
        # clipe com velocidade alterada: na mídia o trecho dura dur × velocidade
        cmd += ["-ss", f"{a['inSec']:.6f}", "-t", f"{a['dur'] * speed_of(a):.6f}", "-i", a["src"]]
    parts, labels = [], []
    for i, a in enumerate(piece["audios"]):
        ms = max(0, int(round(a["offset"] * 1000)))
        parts.append(f"[{i}:a]{atempo(speed_of(a))}aresample=48000,aformat=channel_layouts=stereo,adelay={ms}|{ms}[a{i}]")
        labels.append(f"[a{i}]")
    mix = "".join(labels) + (f"amix=inputs={len(labels)}:normalize=0" if len(labels) > 1 else "anull")
    graph = ";".join(parts + [mix + f",apad,atrim=0:{dur:.6f}[out]"])
    run(cmd + ["-filter_complex", graph, "-map", "[out]", "-ac", "2", "-ar", "48000", out])


def prepare(ffmpeg, block, fps, work, size=None):
    """um bloco = os trechos colados em ordem. Vídeo (sem áudio, no fps da
    sequência, com o número exato de frames de cada trecho) + áudio dos mesmos
    trechos, colado na mesma ordem, em MP3 320k (o Higgsfield recebe áudio como
    MP3, igual ao sistema da pasta)"""
    b = block["index"]
    rate = fps_value(fps)
    # todos os trechos no mesmo tamanho de imagem: encaixa sem cortar (o Duck
    # compensa a escala na volta)
    fit = ""
    if size and size.get("w") and size.get("h"):
        W, H = int(size["w"]), int(size["h"])
        fit = f",scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1"
    vparts, aparts = [], []
    for k, p in enumerate(block["pieces"]):
        dur = p["frames"] / rate
        vk = os.path.join(work, f"b{b}_{k}.mp4")
        ak = os.path.join(work, f"b{b}_{k}.wav")
        run([ffmpeg, "-y", "-v", "error", "-ss", f"{p['inSec']:.6f}", "-i", p["src"], "-an",
             # se a mídia acabar antes, repete o último quadro: o número de frames tem que ser exato
             # velocidade alterada na timeline: aplica a mesma aqui (setpts) antes de contar os frames
             "-vf", (f"setpts=PTS/{speed_of(p):.6f}," if abs(speed_of(p) - 1) > 0.001 else "") + f"fps={fps}{fit},tpad=stop_mode=clone:stop=-1", "-frames:v", str(p["frames"]),
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p", "-r", str(fps), vk])
        piece_audio(ffmpeg, p, dur, ak)
        vparts.append(vk)
        aparts.append(ak)
    vid = os.path.join(work, f"bloco{b}_video.mp4")
    aud = os.path.join(work, f"bloco{b}_audio.mp3")
    lst = os.path.join(work, f"bloco{b}_lista.txt")
    with open(lst, "w", encoding="utf-8") as f:
        for v in vparts:
            f.write("file '" + v.replace("'", "'\\''") + "'\n")
    run([ffmpeg, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", vid])
    cmd = [ffmpeg, "-y", "-v", "error"]
    for a in aparts:
        cmd += ["-i", a]
    graph = "".join(f"[{i}:a]" for i in range(len(aparts))) + f"concat=n={len(aparts)}:v=0:a=1[out]"
    run(cmd + ["-filter_complex", graph, "-map", "[out]", "-c:a", "libmp3lame", "-b:a", "320k", aud])
    return vid, aud


def upload(mcp, files):
    """sobe os arquivos (PUT nas URLs assinadas) e confirma; devolve os media_id na ordem"""
    res = mcp.call("media_upload", {"files": [{"filename": os.path.basename(f)} for f in files]})
    ups = res.get("uploads") or find_all(res, "uploads")[0]
    ids = []
    for f, up in zip(files, ups):
        with open(f, "rb") as fh:
            r = requests.put(up["upload_url"], data=fh.read(), timeout=600,
                             headers={"Content-Type": up.get("content_type") or "application/octet-stream", "User-Agent": UA})
        if r.status_code != 200:
            raise RuntimeError(f"o envio do arquivo falhou ({r.status_code})")
        ids.append(up["media_id"])
    for kind in ("video", "audio"):
        mine = [i for f, i in zip(files, ids) if (f.endswith(".mp4") == (kind == "video"))]
        if mine:
            mcp.call("media_confirm", {"type": kind, "media_ids": mine})
    return ids


# CANCELAR (23/10, pedido dele): o botão "Cancelar" do Processos cria o arquivo job["cancelar"]. Os scripts conferem
# antes de cada envio PAGO e entre os itens, e param ali. O que já foi pedido na plataforma NÃO é cancelado lá (já foi
# cobrado); os arquivos de retomada (wan-estado.json, heygen-estado.json) ficam intactos. Usado também por wan.py,
# heygen.py, estender.py e print-ia.py.
def cancelou(job):
    c = job.get("cancelar") if isinstance(job, dict) else None
    return bool(c) and os.path.exists(c)


def resumo_cancelado(prontos, pedidos, nao_enviados, plataforma, retoma=False):
    """frase curta do que ficou: 'Cancelado: 1 pronto; 2 já pedidos … ; 3 não enviados (nada cobrado).'"""
    partes = []
    if prontos:
        partes.append(f"{prontos} pronto(s)")
    if pedidos:
        partes.append(f"{pedidos} já pedido(s) ao {plataforma} continuam lá (já cobrados)"
                      + (": rode de novo com a mesma seleção que o Duck retoma sem pagar de novo" if retoma else ", só no site deles"))
    if nao_enviados:
        partes.append(f"{nao_enviados} não enviado(s) (nada cobrado)")
    return "Cancelado: " + ("; ".join(partes) if partes else "nada foi enviado") + "."


def say(job, stage, k, msg, frac=-1, eta=None):
    left = -1 if eta is None else int(getattr(eta, "remaining", -1))
    try:
        with open(job["progress"], "w", encoding="utf-8") as f:
            # 4º campo = sinal de vida; 5º = andamento 0..1 (a barrinha do aviso);
            # 6º = segundos que faltam (previsão refeita a cada atualização)
            f.write(f"{stage}|{k}|{msg}|{int(time.time())}|{frac:.4f}|{left}")
    except OSError:
        pass


# ---------------- prazo realista ----------------
# Pedido do usuário (05/10/2026): a barrinha tem que dar um prazo realista e ser
# recalculada sempre. O Duck guarda quanto cada etapa demorou de verdade nas
# rodadas anteriores (%TEMP%\duck\lipsync-tempos.json) e usa a mediana:
#   preparar+enviar: segundos por segundo de vídeo; gerar: segundos por bloco.
# A cada atualização o fim previsto é refeito com o que já aconteceu: bloco que
# passou do previsto ganha mais tempo, bloco pronto sai da conta.
TEMPOS = os.path.join(os.environ.get("TEMP", "."), "duck", "lipsync-tempos.json")


def median(v, default):
    v = sorted(x for x in v if x and x > 0)
    return v[len(v) // 2] if v else default


class Eta:
    def __init__(self, blocks, fps):
        try:
            with open(TEMPOS, encoding="utf-8") as f:
                self.hist = json.load(f)
        except (OSError, ValueError):
            self.hist = {}
        rate = fps_value(fps)
        self.secs = [sum(p["frames"] for p in b["pieces"]) / rate for b in blocks]
        self.prep_rate = median(self.hist.get("prep", []), 2.0)   # s por s de vídeo
        self.gen = median(self.hist.get("gen", []), 150.0)        # s por bloco
        self.t0 = time.time()
        self.submitted = {}   # índice → hora do envio
        self.finished = {}    # índice → hora em que ficou pronto
        self.prep_done = 0    # blocos já preparados e enviados
        self.prep_log = []

    def block_sent(self, idx, started):
        now = time.time()
        self.submitted[idx] = now
        self.prep_done += 1
        if self.secs[self.prep_done - 1] > 0:
            self.prep_log.append((now - started) / self.secs[self.prep_done - 1])

    def block_done(self, idx):
        self.finished[idx] = time.time()

    def frac(self):
        now = time.time()
        # tempo até terminar de preparar/enviar o que falta
        left_prep = sum(self.secs[self.prep_done:]) * self.prep_rate
        # fim previsto de cada bloco ainda gerando (o atrasado ganha mais um pedaço)
        ends = []
        for idx, t in self.submitted.items():
            if idx in self.finished:
                continue
            due = t + self.gen
            ends.append(due if due > now else now + max(15.0, (now - t) * 0.25))
        if self.prep_done < len(self.secs):
            ends.append(now + left_prep + self.gen)
        remaining = (max(ends) - now if ends else 0) + 5 * (len(self.secs) - len(self.finished))  # ~5 s para baixar cada um
        elapsed = now - self.t0
        self.remaining = remaining
        f = min(0.99, elapsed / max(1.0, elapsed + remaining))
        # a barrinha nunca volta: se atrasar, ela só anda mais devagar (o tempo
        # que falta é que aumenta)
        self.last = max(getattr(self, "last", 0.0), f)
        return self.last

    def save(self):
        gens = [self.finished[i] - self.submitted[i] for i in self.finished if i in self.submitted and self.finished[i]]
        self.hist["prep"] = (self.hist.get("prep", []) + self.prep_log)[-30:]
        self.hist["gen"] = (self.hist.get("gen", []) + gens)[-30:]
        try:
            with open(TEMPOS, "w", encoding="utf-8") as f:
                json.dump(self.hist, f)
        except OSError:
            pass


def pedir_geracao(mcp, job, vid_id, aud_id):
    """Pede o lipsync de um bloco já enviado; devolve (ids do job, resposta crua)."""
    g = mcp.call("generate_video", {"params": {
        "model": "sync_so", "sync_mode": job.get("sync_mode", "cut_off"),
        "medias": [{"role": "input_video", "value": vid_id}, {"role": "input_audio", "value": aud_id}]}})
    return [x for x in find_all(g, "job_id") + find_all(g, "id") if isinstance(x, str) and UUID.fullmatch(x)], g


def gravar_parcial(job, result):
    """15/10: guarda o que já se sabe (job_id, url, arquivos) ao lado do resultado — se cair no meio,
    dá para recuperar o que já foi pago."""
    try:
        with open(job["result"] + ".parcial", "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False)
    except OSError:
        pass


# ------------------------------------------------------------------ Magnific (04/11/2026)
# Pedido dele ("o Higgsfield está sem crédito"): refazer a boca pelo Magnific (video_speak, vídeo + voz), com o login do
# Duck Manager › Conexões › Magnific. Mesmos blocos (prepare), mesmo progresso, mesmo Cancelar; 1 tentativa a mais se o
# Magnific falhar sozinho. A conexão é a do AI Studio (aistudio\magnific.py: nunca repete sozinho um pedido que cobra).
MG_SYNC = {"lipsync-2.0": "Lipsync 2.0", "veed-sync-2-v2v": "Veed Sync 2.0", "latentsync": "LatentSync"}


def _magnific():
    pasta = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "aistudio")
    if pasta not in sys.path:
        sys.path.insert(0, pasta)
    import magnific   # noqa: E402
    return magnific


def mg_pedir(h, job, vid_id, aud_id):
    """pede o lipsync de um bloco já enviado ao Magnific; devolve o identificador"""
    modo = job.get("mg_modelo") if job.get("mg_modelo") in MG_SYNC else "lipsync-2.0"
    a = {"videoUrl": vid_id, "audioUrl": aud_id, "mode": modo}
    if modo.startswith("veed"):
        a["resolution"] = "720p"   # o Veed faz no máximo 720p
    r = h.mcp.call("video_speak", a)   # NÃO repete sozinho: cada chamada cobra
    cri = [c.get("identifier") for c in (r or {}).get("creations") or [] if isinstance(c, dict)]
    cri += [r.get("identifier")] if isinstance(r, dict) and r.get("identifier") else []
    # 04/11 (teste real): o video_speak responde {"creation": {...}} (no singular); o video_generate, {"creations": [...]}
    cri += [r["creation"].get("identifier")] if isinstance(r, dict) and isinstance(r.get("creation"), dict) else []
    cri = [c for c in dict.fromkeys(cri) if c]
    if not cri:
        raise RuntimeError("o Magnific não devolveu o número do pedido — ele PODE ter sido criado (e cobrado): confira no site do Magnific (projeto Personal) antes de tentar de novo. Resposta: " + json.dumps(r, ensure_ascii=False)[:200])
    return cri[0]


def main_magnific(job):
    result = {"blocks": []}
    MG = _magnific()
    if not MG.conectado():
        raise RuntimeError("conecte o Magnific (Duck Manager › aba Conexões › Magnific). Nada foi enviado nem cobrado.")
    ffmpeg = find_ffmpeg(job.get("ffmpeg"))
    if not ffmpeg:
        raise RuntimeError("não achei o ffmpeg")
    work, out_dir = job["work_dir"], job["out_dir"]
    os.makedirs(work, exist_ok=True)
    os.makedirs(out_dir, exist_ok=True)
    h = MG.Magnific()
    nome_mg = "Magnific (" + MG_SYNC.get(job.get("mg_modelo"), "Lipsync 2.0") + ")"
    pairs = job["blocks"]
    n = len(pairs)
    eta = Eta(pairs, job["fps"])
    jobs, parou, nao_enviados = {}, False, 0
    for i, p in enumerate(pairs):
        res = {"index": p["index"], "ok": False, "file": "", "error": ""}
        result["blocks"].append(res)
        t_block = time.time()
        try:
            if not cancelou(job):
                say(job, "preparando", i, f"Preparando o bloco {i + 1} de {n}…", eta.frac(), eta)
                vid, aud = prepare(ffmpeg, p, job["fps"], work, job.get("size"))
                say(job, "enviando", i, f"Enviando o bloco {i + 1} de {n} para o {nome_mg}…", eta.frac(), eta)
                vid_id, aud_id = h.subir(vid), h.subir(aud)
            if cancelou(job):   # (o envio do arquivo é grátis; o pedido abaixo é o que cobra)
                parou = True
                for q in pairs[i:]:
                    if q is not p:
                        result["blocks"].append({"index": q["index"], "ok": False, "file": "", "error": "não enviado (cancelado)"})
                    eta.finished[q["index"]] = None
                res["error"] = "não enviado (cancelado)"
                nao_enviados = len(pairs) - i
                break
            ident = mg_pedir(h, job, vid_id, aud_id)
            jobs[p["index"]] = {"job": ident, "res": res, "name": p["name"], "vid": vid_id, "aud": aud_id, "tent": 1,
                                "frames": sum(int(q["frames"]) for q in p["pieces"])}
            eta.block_sent(p["index"], t_block)
        except Exception as e:  # noqa: BLE001 — um bloco com erro não para os outros
            res["error"] = str(e)
            eta.block_sent(p["index"], t_block)
            eta.finished[p["index"]] = None
            if "conect" in str(e).lower() or "PODE ter sido criado" in str(e):
                # sem conexão (ou caiu no pedido que cobra): não manda mais nenhum; espera os que já foram pedidos
                for q in pairs[i + 1:]:
                    result["blocks"].append({"index": q["index"], "ok": False, "file": "", "error": "não enviado: " + str(e)})
                    eta.finished[q["index"]] = None
                if not jobs:
                    raise
                break
        res["job_id"] = jobs.get(p["index"], {}).get("job", "")
        gravar_parcial(job, result)
    started = time.time()
    pending = dict(jobs)
    while pending and time.time() - started < 90 * 60:
        if cancelou(job):
            parou = True
            break
        done = n - len(pending)
        say(job, "gerando", done, f"O {nome_mg} está gerando… {done} de {n} prontos", eta.frac(), eta)
        for idx, s in list(pending.items()):
            try:
                w = h.mcp.call("creations_wait", {"identifiers": [s["job"]], "timeoutSeconds": 5})
            except Exception:  # noqa: BLE001 — rede oscilou: pergunta de novo
                continue
            it = next((x for x in (w or {}).get("results") or [] if isinstance(x, dict) and x.get("identifier") == s["job"]), {})
            st = str(it.get("status") or "").lower()
            if st in MG.STATUS_OK:
                r2 = it.get("results") or {}
                us = [r2.get("url")] if isinstance(r2, dict) and r2.get("url") else [x.get("url") for x in r2 if isinstance(x, dict) and x.get("url")] if isinstance(r2, list) else []
                if not us:
                    d = h.mcp.call("creations_get", {"creationIdentifier": s["job"]})
                    us = [d.get("url")] if isinstance(d, dict) and d.get("url") else []
                if not us:
                    continue
                s["res"]["url"] = us[0]
                say(job, "baixando", done, f"Baixando {done + 1} de {n}…", eta.frac(), eta)
                raw = os.path.join(work, f"par{idx}_saida.mp4")
                try:
                    with requests.get(us[0], stream=True, timeout=(30, 120), headers={"User-Agent": UA}) as d:
                        d.raise_for_status()
                        with open(raw, "wb") as f:
                            for chunk in d.iter_content(1 << 20):
                                f.write(chunk)
                    safe = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in s["name"])[:40].strip() or "clipe"
                    final = os.path.join(out_dir, f"{safe} - lipsync {time.strftime('%H%M%S')}-{idx}.mp4")
                    # 04/11 (teste real): o LatentSync devolveu 2,56 s em 25 fps para um bloco de 3 s em 30 fps. Acerta para o fps
                    # e o número EXATO de quadros da sequência SEM esticar (o tempo de cada quadro fica o mesmo: a boca continua
                    # no lugar); faltando, o último quadro segura. O áudio fica o da timeline.
                    run([ffmpeg, "-y", "-v", "error", "-i", raw, "-an", "-vf", f"fps={job['fps']},tpad=stop_mode=clone:stop=-1",
                         "-frames:v", str(s["frames"]), "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p",
                         "-r", str(job["fps"]), final])
                    try:
                        veio = float(subprocess.run([os.path.join(os.path.dirname(ffmpeg), os.path.basename(ffmpeg).replace("ffmpeg", "ffprobe")), "-v", "error", "-show_entries", "format=duration",
                                                     "-of", "csv=p=0", raw], capture_output=True, text=True).stdout.strip() or 0)
                    except Exception:  # noqa: BLE001
                        veio = 0
                    falta = s["frames"] / fps_value(job["fps"]) - veio
                    if veio and falta > 0.5:
                        s["res"]["aviso"] = f"o {nome_mg} devolveu {falta:.1f} s a menos: o fim do bloco ficou com o último quadro parado"
                except Exception as e:  # noqa: BLE001
                    s["baixar_falhas"] = s.get("baixar_falhas", 0) + 1
                    if s["baixar_falhas"] < 4:
                        time.sleep(5 * s["baixar_falhas"])
                        continue
                    pending.pop(idx)
                    eta.finished[idx] = None
                    s["res"]["error"] = f"o vídeo ficou pronto no Magnific, mas não consegui baixar ({e}). Ele está no site deles (projeto Personal)."
                    continue
                pending.pop(idx)
                eta.block_done(idx)
                s["res"]["ok"], s["res"]["file"] = True, final
                gravar_parcial(job, result)
            elif st in MG.STATUS_FALHA:
                bloqueou = st in ("nsfw", "moderated", "blocked")
                # revisão 04/11: NÃO tenta de novo sozinho no Magnific (não se sabe se a falha devolve o crédito: pagaria 2x)
                if False and not bloqueou and st not in ("canceled", "cancelled") and s.get("tent", 1) < 2 and not cancelou(job):
                    s["tent"] = 2
                    try:
                        s["job"] = mg_pedir(h, job, s["vid"], s["aud"])
                        s["res"]["tentativas"] = 2
                        continue
                    except Exception:  # noqa: BLE001
                        pass
                pending.pop(idx)
                eta.finished[idx] = None
                s["res"]["error"] = "o Magnific bloqueou pela moderação de conteúdo" if bloqueou else (
                    f"o Magnific não conseguiu gerar ({it.get('error') or st})" + (", mesmo tentando 2 vezes" if s.get("tent", 1) >= 2 else ""))
        if pending:
            time.sleep(8)
    for s in pending.values():
        s["res"]["error"] = ("cancelado: o pedido continua no Magnific (já cobrado), só no site deles" if parou else "demorou demais no Magnific")
    with open(job["result"], "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False)
    if parou:
        prontos = sum(1 for b in result["blocks"] if b.get("ok"))
        say(job, "erro", 0, resumo_cancelado(prontos, len(pending), nao_enviados, "Magnific"))
        try:
            os.remove(job["cancelar"])
        except OSError:
            pass
        return
    eta.save()
    say(job, "fim", n, "Pronto", 1)


def main_job(job_path):
    with open(job_path, encoding="utf-8") as f:
        job = json.load(f)
    if job.get("provedor") == "magnific":   # 04/11: caminho próprio (o do Higgsfield abaixo continua igual)
        try:
            return main_magnific(job)
        except Exception as e:  # noqa: BLE001
            if not os.path.exists(job["result"]):
                with open(job["result"], "w", encoding="utf-8") as f:
                    json.dump({"blocks": []}, f, ensure_ascii=False)
            say(job, "erro", 0, str(e))
            return
    result = {"blocks": []}
    try:
        ffmpeg = find_ffmpeg(job.get("ffmpeg"))
        if not ffmpeg:
            raise RuntimeError("não achei o ffmpeg")
        work, out_dir = job["work_dir"], job["out_dir"]
        os.makedirs(work, exist_ok=True)
        os.makedirs(out_dir, exist_ok=True)
        mcp = Mcp()
        pairs = job["blocks"]
        n = len(pairs)
        eta = Eta(pairs, job["fps"])
        jobs = {}
        parou = False   # cancelado por ele (23/10)
        nao_enviados = 0
        for i, p in enumerate(pairs):
            res = {"index": p["index"], "ok": False, "file": "", "error": ""}
            result["blocks"].append(res)
            t_block = time.time()
            try:
                if not cancelou(job):
                    say(job, "preparando", i, f"Preparando o bloco {i + 1} de {n}…", eta.frac(), eta)
                    vid, aud = prepare(ffmpeg, p, job["fps"], work, job.get("size"))
                    say(job, "enviando", i, f"Enviando o bloco {i + 1} de {n} para o Higgsfield…", eta.frac(), eta)
                    vid_id, aud_id = upload(mcp, [vid, aud])
                if cancelou(job):   # (o envio do arquivo é grátis; o pedido abaixo é o que cobra)
                    parou = True
                    for q in pairs[i:]:
                        if q is not p:
                            result["blocks"].append({"index": q["index"], "ok": False, "file": "", "error": "não enviado (cancelado)"})
                        eta.finished[q["index"]] = None
                    res["error"] = "não enviado (cancelado)"
                    nao_enviados = len(pairs) - i
                    break
                ids, g = pedir_geracao(mcp, job, vid_id, aud_id)
                if not ids:
                    raise RuntimeError("o Higgsfield não devolveu o job: " + json.dumps(g, ensure_ascii=False)[:200])
                jobs[p["index"]] = {"job": ids[0], "res": res, "name": p["name"], "vid": vid_id, "aud": aud_id, "tent": 1}
                eta.block_sent(p["index"], t_block)
            except Exception as e:  # noqa: BLE001 — um par com erro não para os outros
                res["error"] = str(e)
                eta.block_sent(p["index"], t_block)
                eta.finished[p["index"]] = None  # não vai gerar: sai da conta (e do histórico)
                if "conect" in str(e):
                    if not jobs:
                        raise
                    # 15/10: conexão caiu depois de já ter pedido (e pago) blocos: não manda mais nenhum,
                    # mas continua esperando e baixando os que já foram pedidos
                    for q in pairs[i + 1:]:
                        result["blocks"].append({"index": q["index"], "ok": False, "file": "", "error": "não enviado: " + str(e)})
                        eta.finished[q["index"]] = None
                    break
            res["job_id"] = jobs.get(p["index"], {}).get("job", "")
            gravar_parcial(job, result)
        started = time.time()
        pending = dict(jobs)
        erros_seguidos = 0
        while pending and time.time() - started < 90 * 60:
            if cancelou(job):   # para de esperar: o que já foi pedido continua no Higgsfield (já cobrado)
                parou = True
                break
            done = n - len(pending)
            say(job, "gerando", done, f"O Higgsfield está gerando… {done} de {n} prontos", eta.frac(), eta)
            group = list(pending.items())[:12]
            try:
                w = mcp.call("jobs_wait", {"jobs": [{"index": idx, "job_id": s["job"]} for idx, s in group], "timeout_seconds": 10})
                erros_seguidos = 0
            except Exception:  # noqa: BLE001 — rede oscilou: tenta de novo
                erros_seguidos += 1
                if erros_seguidos % 6 == 0:   # ~30 s seguidos com erro: renova token e sessão
                    try:
                        mcp.renovar()
                    except Exception:  # noqa: BLE001
                        pass
                time.sleep(5)
                continue
            items = next((w[k] for k in ("jobs", "results", "items") if isinstance(w.get(k), list)), None)
            if items is None:
                found = [x for x in find_all(w, "jobs") + find_all(w, "results") if isinstance(x, list)]
                items = found[0] if found else []
            for it in items:
                if not isinstance(it, dict):
                    continue
                idx = it.get("index")
                if idx not in pending:
                    continue
                st = str(it.get("status", "")).lower()
                urls = [u for u in find_all(it, "url") + find_all(it, "result_url") + find_all(it, "urls") if isinstance(u, str) and ".mp4" in u]
                if st in ("completed", "succeeded", "success") and urls:
                    # 15/10: só sai da lista depois de baixar; erro de rede num bloco não perde os outros (já pagos)
                    s = pending[idx]
                    s["res"]["url"] = urls[0]
                    say(job, "baixando", done, f"Baixando {done + 1} de {n}…", eta.frac(), eta)
                    raw = os.path.join(work, f"par{idx}_saida.mp4")
                    try:
                        with requests.get(urls[0], stream=True, timeout=(30, 120), headers={"User-Agent": UA}) as d:
                            d.raise_for_status()
                            with open(raw, "wb") as f:
                                for chunk in d.iter_content(1 << 20):
                                    f.write(chunk)
                        safe = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in s["name"])[:40].strip() or "clipe"
                        final = os.path.join(out_dir, f"{safe} - lipsync {time.strftime('%H%M%S')}-{idx}.mp4")
                        run([ffmpeg, "-y", "-v", "error", "-i", raw, "-an", "-c:v", "copy", final])  # o áudio fica o da timeline
                    except Exception as e:  # noqa: BLE001
                        s["baixar_falhas"] = s.get("baixar_falhas", 0) + 1
                        if s["baixar_falhas"] < 4:
                            say(job, "baixando", done, f"A internet oscilou baixando o bloco {idx + 1}: tentando de novo…", eta.frac(), eta)
                            time.sleep(5 * s["baixar_falhas"])
                            continue
                        pending.pop(idx)
                        eta.finished[idx] = None
                        s["res"]["error"] = f"o vídeo ficou pronto no Higgsfield, mas não consegui baixar ({e}). Ele está no site deles."
                        continue
                    pending.pop(idx)
                    eta.block_done(idx)
                    s["res"]["ok"], s["res"]["file"] = True, final
                    gravar_parcial(job, result)
                elif st in ("failed", "nsfw", "canceled", "cancelled", "error", "rejected"):
                    s = pending[idx]
                    # pedido dele (10/10/2026): quando o Higgsfield FALHA sozinho, tenta mais uma vez
                    # com os mesmos arquivos já enviados (recusa por conteúdo/cancelado não repete)
                    if st in ("failed", "error") and s.get("tent", 1) < 2 and not cancelou(job):
                        s["tent"] = 2
                        try:
                            ids, _g = pedir_geracao(mcp, job, s["vid"], s["aud"])
                        except Exception:  # noqa: BLE001
                            ids = []
                        if ids:
                            s["job"] = ids[0]
                            s["res"]["tentativas"] = 2
                            say(job, "gerando", done, f"O Higgsfield falhou num bloco: tentando de novo… {done} de {n} prontos", eta.frac(), eta)
                            continue
                    s = pending.pop(idx)
                    eta.finished[idx] = None  # falhou: sai da conta, mas não entra no histórico
                    s["res"]["error"] = "o Higgsfield recusou (conteúdo sensível?)" if st == "nsfw" else (
                        f"o Higgsfield não conseguiu gerar ({st})" + (", mesmo tentando 2 vezes" if s.get("tent", 1) >= 2 else ""))
            time.sleep(int(w.get("poll_after_seconds", 3) or 3) if isinstance(w, dict) else 3)
        for s in pending.values():
            s["res"]["error"] = ("cancelado: o pedido continua no Higgsfield (já cobrado), só no site deles" if parou
                                 else "demorou demais no Higgsfield")
        with open(job["result"], "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False)
        if parou:
            # "erro|Cancelado…": o Duck não fica esperando (retomar/fila) e põe na timeline o que já ficou pronto
            prontos = sum(1 for b in result["blocks"] if b.get("ok"))
            say(job, "erro", 0, resumo_cancelado(prontos, len(pending), nao_enviados, "Higgsfield"))
            try:   # confirma que parou: o Duck só libera a fila do Lipsync depois disso (lipsync.js › pythonAlive)
                os.remove(job["cancelar"])
            except OSError:
                pass
            return
        eta.save()  # a próxima previsão aprende com esta rodada
        say(job, "fim", n, "Pronto", 1)
    except Exception as e:  # noqa: BLE001
        with open(job["result"], "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False)
        say(job, "erro", 0, str(e))


def main():
    arg = sys.argv[1] if len(sys.argv) > 1 else "status"
    out = os.path.join(os.environ.get("TEMP", "."), "duck", "lipsync-login.txt")
    if arg in ("login", "status"):
        try:
            if arg == "login":
                login()
            Mcp()  # confere de verdade
            msg = "ok|conectado"
        except Exception as e:  # noqa: BLE001
            msg = "erro|" + str(e)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            f.write(msg)
        print(msg)
        return
    main_job(arg)


if __name__ == "__main__":
    main()
