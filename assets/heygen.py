# Lipsync pelo HeyGen (16/10/2026) — chamado pelo tools/heygen-lipsync.js via tools/_ia.js (Duck.ia.rodar).
#   python heygen.py <job.json>
# 20/10/2026 (pedido do Murilo): SÓ pela conexão oficial MCP do HeyGen (https://mcp.heygen.com/mcp/v1), com o login da
# pessoa — SEM chave de API (ela foi removida de vez; quem não tem plano no site do HeyGen fica sem HeyGen).
# Login: Duck Manager › aba Conexões › HeyGen › Conectar (OAuth com PKCE em api2.heygen.com/v1/oauth). Fica CIFRADO
# pelo Windows em %APPDATA%\Duck\heygen-mcp.dat (assets\login_cifrado.py). Aqui só lemos e renovamos (refresh_token).
# Ferramentas do MCP usadas (nomes e campos conferidos no MCP de verdade em 20/10, sem gastar nada):
#   create_asset_upload_batch {files:[{filename, content_type, size_bytes}]} → {batch_id, items:[{asset_id, upload_url,
#       upload_headers, max_bytes (200 MB)}]} → PUT do arquivo no upload_url → complete_asset_batch {batchId} →
#       get_asset_batch {batchId} até items[0].status == completed (o id do asset vem em "video_id")
#   create_lipsync {video:{type:"asset_id",asset_id}, audio:{…}, mode, title, enableDynamicDuration, keepTheSameFormat…}
#   get_lipsync {lipsyncId} → status pending | running | completed | failed; video_url; failure_message
#   list_lipsyncs {limit} → {items:[{id, title, status}]}  (confere se um pedido já existe antes de pedir de novo)
#   create_video_translation / get_video_translation / list_video_translations (Right Click › Traduzir o vídeo)
#   list_voices / create_speech (AI Studio › áudio)   ·   get_current_user (saldo)   ·   delete_asset
#
# job: fps ("ticks/frame"), size {w,h}, out_dir, work_dir, estado (json do que já foi pedido), modo
#      ("precision" | "speed"), blocks [{index, name, pieces}] (mesmo formato do lipsync.py), progress, result,
#      ffmpeg (opcional), api (só nos testes: endereço do MCP de mentira), espera (só nos testes: multiplica as esperas)
# result: {ok, blocks: [{index, ok, file, error, lipsync_id}]}  — gravado ANTES do "fim".
#
# Cuidados com dinheiro:
# - cada bloco tem uma "assinatura" (o que vai nele). O estado guarda o lipsync_id de cada assinatura: rodar de
#   novo a mesma seleção (Duck recarregou, PC desligou) RETOMA o pedido que já existe em vez de pedir outro.
# - o título do pedido no HeyGen leva a assinatura: antes de pedir, confere na lista se já existe um igual.
# - se o pedido de criar falhar sem resposta clara (internet caiu, 5xx), NÃO pede de novo às cegas: confere na
#   lista algumas vezes; só pede de novo se ele com certeza não saiu do PC.
#
# Compatível com o rightclick\acoes.py: chaves() (agora devolve ["mcp"] se o login existe), HeyGen(API, k) (o k é
# ignorado), subir/criar/ver/achar/baixar, Recusa, Incerto, pedido("GET", "/v3/lipsyncs/<id>" | "/v3/video-translations/<id>").
import hashlib
import json
import os
import re
import sys
import threading
import time
import uuid

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lipsync as LS  # noqa: E402  (prepare, find_ffmpeg, run, fps_value)
import login_cifrado  # noqa: E402

MCP_URL = "https://mcp.heygen.com/mcp/v1"
API = MCP_URL            # nome antigo (o acoes.py faz HeyGen(HG.API, k))
AUTH = "https://api2.heygen.com/v1/oauth"
APPDATA = os.environ.get("APPDATA", os.path.expanduser("~"))
LIMITE_ARQUIVO = 200 * 1024 * 1024   # o upload do MCP aceita até 200 MB por arquivo (max_bytes)
UA = "duck-premiere/heygen"
CONECTE = "Conecte o HeyGen no Duck Manager › aba Conexões › HeyGen › Conectar"
RECUSAS_CONSULTA = 12   # 30/10: consulta recusada (429/plano) 12 vezes seguidas (~2 min) antes de desistir de esperar o bloco
_TRAVA = threading.Lock()


class Recusa(Exception):
    """a conta não serve para isto (sem crédito, plano sem acesso, limite)"""


class Incerto(Exception):
    """o pedido pode ter chegado ou não (sem resposta / 5xx)"""

    def __init__(self, msg, nao_saiu=False):
        super().__init__(msg)
        self.nao_saiu = nao_saiu   # True = com certeza NÃO saiu do PC (não conectou): pode pedir de novo


# ---------------- login (só lê e renova: entrar é no Duck Manager) ----------------
def arquivo_login():
    return os.path.join(os.environ.get("APPDATA", APPDATA), "Duck", "heygen-mcp.dat")


def load_token():
    d = login_cifrado.ler(arquivo_login())
    return d if d and (d.get("access_token") or d.get("refresh_token")) else None


def conectado():
    return load_token() is not None


def chaves():
    """compatibilidade (acoes.py, audio.py): uma "conta" só — o login do MCP. Sem login: erro com o recado certo."""
    if conectado():
        return ["mcp"]
    raise RuntimeError(CONECTE)


def access_token(forcar=False, usado=None):
    """token válido (renova com 10 min de folga). forcar=True (401): renova — a não ser que outro já tenha renovado."""
    with _TRAVA, login_cifrado.TravaEntreProgramas(arquivo_login()):   # 14/12: também entre programas
        tok = load_token()
        if not tok:
            raise RuntimeError(CONECTE)
        if forcar and usado and tok.get("access_token") and tok["access_token"] != usado:
            return tok["access_token"]
        vale = max(60, int(tok.get("expires_in") or 3600) - 600)
        if tok.get("access_token") and not forcar and time.time() - float(tok.get("saved_at") or 0) < vale:
            return tok["access_token"]
        if tok.get("refresh_token") and tok.get("client_id"):
            try:
                r = requests.post(AUTH + "/token", headers={"User-Agent": UA}, timeout=30, data={
                    "grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
                    "client_id": tok["client_id"], "resource": MCP_URL})
            except (requests.ConnectionError, requests.Timeout):
                raise RuntimeError("sem internet para renovar a conexão com o HeyGen")
            if r.ok:
                novo = r.json()
                novo["client_id"] = tok["client_id"]
                novo.setdefault("refresh_token", tok["refresh_token"])
                novo["saved_at"] = time.time()
                login_cifrado.gravar(arquivo_login(), novo)
                return novo["access_token"]
            # outro programa (o Manager, outro trabalho) pode ter renovado agora e invalidado o refresh antigo: relê
            de_novo = load_token()
            if de_novo and de_novo.get("access_token") and de_novo["access_token"] != tok.get("access_token"):
                return de_novo["access_token"]
        raise RuntimeError("a conexão com o HeyGen venceu: " + CONECTE + " (Desconectar e Conectar de novo)")


def say(job, etapa, msg, frac=-1.0, falta=-1, n=0):
    try:
        with open(job["progress"], "w", encoding="utf-8") as f:
            f.write(f"{etapa}|{n}|{msg}|{int(time.time())}|{frac:.4f}|{int(falta)}")
    except OSError:
        pass


def _nao_saiu(e):
    """o erro de conexão aconteceu ANTES de o pedido sair do PC?"""
    return isinstance(e, requests.ConnectTimeout) or (isinstance(e, requests.ConnectionError) and any(
        s in str(e) for s in ("NewConnectionError", "Failed to establish", "getaddrinfo", "Name or service")))


# ---------------- conversa com o MCP do HeyGen ----------------
class Mcp:
    def __init__(self, url=None, espera=1.0):
        self.url = url or MCP_URL
        self.espera = espera
        self.token = access_token()
        self.session = None
        self.n = 0
        self.renovando = False
        self._trava = threading.Lock()
        self.iniciar()

    def iniciar(self):
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "duck-premiere", "version": "2.20"}}, tentativas=3)
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def renovar(self):
        """token vencido (401) ou sessão perdida (404): token novo e outra sessão"""
        self.renovando = True
        try:
            self.token = access_token(forcar=True, usado=self.token)
            self.session = None
            self.iniciar()
        finally:
            self.renovando = False

    def _post(self, corpo, tentativas=1, renovou=False):
        h = {"Authorization": f"Bearer {self.token}", "User-Agent": UA, "Content-Type": "application/json",
             "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}
        if self.session:
            h["Mcp-Session-Id"] = self.session
        r = None
        for k in range(tentativas):
            ultima = k == tentativas - 1
            try:
                r = requests.post(self.url, headers=h, json=corpo, timeout=300)
            except (requests.ConnectionError, requests.Timeout) as e:
                if ultima:
                    raise Incerto(f"o HeyGen não respondeu ({e})", nao_saiu=_nao_saiu(e))
                time.sleep(4 * (k + 1) * self.espera)
                continue
            if r.status_code >= 500 and not ultima:
                time.sleep(4 * (k + 1) * self.espera)
                continue
            break
        # 401 = token vencido; 404 com sessão = sessão expirou: o pedido NÃO foi feito → renova e repete uma vez
        if (r.status_code == 401 or (r.status_code == 404 and self.session)) and not renovou and not self.renovando:
            try:
                self.renovar()
            except Exception:  # noqa: BLE001
                pass
            else:
                return self._post(corpo, tentativas, renovou=True)
        if r.status_code == 401:
            raise RuntimeError("o HeyGen recusou a conexão: " + CONECTE + " (Desconectar e Conectar de novo)")
        if r.status_code >= 500:
            raise Incerto(f"o servidor do HeyGen falhou ({r.status_code})")
        if r.status_code >= 400:
            raise RuntimeError(f"o HeyGen recusou o pedido ({r.status_code}): {r.text[:200]}")
        self.session = r.headers.get("Mcp-Session-Id", self.session)
        return r

    def rpc(self, metodo, params, tentativas=3):
        with self._trava:
            self.n += 1
            meu = self.n
        r = self._post({"jsonrpc": "2.0", "id": meu, "method": metodo, "params": params}, tentativas=tentativas)
        if "text/event-stream" in r.headers.get("Content-Type", ""):
            msg = None
            # sem "charset" o requests lê como latin-1 e estraga os acentos: ler como UTF-8
            for linha in r.content.decode("utf-8", "replace").splitlines():
                if linha.startswith("data:"):
                    try:
                        d = json.loads(linha[5:].strip())
                    except ValueError:
                        continue
                    if isinstance(d, dict) and d.get("id") == meu:
                        msg = d
            if msg is None:
                raise Incerto("resposta vazia do HeyGen")
        else:
            try:
                msg = r.json()
            except ValueError:
                raise Incerto("resposta estranha do HeyGen")
        if "error" in msg:
            e = msg["error"]
            raise RuntimeError(f"HeyGen: {e.get('message', e) if isinstance(e, dict) else e}")
        return msg.get("result", {})

    @staticmethod
    def _dados(res):
        data = res.get("structuredContent")
        if isinstance(data, dict) and set(data) == {"result"}:
            data = data["result"]
        if data is None:
            raw = "\n".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
            data = _json_no_texto(raw) if ("{" in raw or "[" in raw) else None
            if data is None:
                data = {"text": raw}
        # 13/12 (erro real: vídeo criado e cobrado, e o Duck não achou o número): o HeyGen às vezes manda {"text": "{...json...}  aviso"}
        if isinstance(data, dict) and set(data) == {"text"} and isinstance(data["text"], str):
            dentro = _json_no_texto(data["text"])
            if isinstance(dentro, dict) and dentro:
                data = dentro
        return data

    def call(self, nome, args, tentativas=3):
        """chama uma ferramenta. Erro do HeyGen: Recusa (crédito/plano), Incerto (5xx) ou RuntimeError (o resto)."""
        res = self.rpc("tools/call", {"name": nome, "arguments": args}, tentativas=tentativas)
        data = self._dados(res)
        if res.get("isError"):
            d = data if isinstance(data, dict) else {"message": str(data)}
            msg = str(d.get("message") or d.get("text") or json.dumps(d, ensure_ascii=False))[:240]
            cod = d.get("status_code")
            try:
                cod = int(cod) if cod is not None else None
            except (TypeError, ValueError):
                cod = None
            low = (msg + " " + str(d.get("error_code") or "")).lower()
            if cod and cod >= 500:
                raise Incerto(f"o servidor do HeyGen falhou ({cod}: {msg})")
            if cod in (402, 403, 429) or re.search(r"\b(credits?|quota|insufficient|balance|plan|subscription)\b", low):
                raise Recusa(f"{cod or ''}: {msg}".strip(": "))
            raise RuntimeError(f"o HeyGen recusou ({nome}: {msg})")
        return data


def _json_no_texto(t):
    """o 1º JSON (objeto ou lista) de um texto, mesmo com frase antes ou depois; None se não houver"""
    for m in re.finditer(r"[{\[]", t or ""):
        try:
            return json.JSONDecoder().raw_decode(t, m.start())[0]
        except ValueError:
            continue
    return None


def _achar_url_audio(d):
    """o endereço do áudio onde quer que venha (audio_url, audioUrl, url, data.audio_url, texto com o link...)"""
    achados = []

    def anda(x, chave=""):
        if isinstance(x, dict):
            for k, v in x.items():
                anda(v, str(k).lower())
        elif isinstance(x, list):
            for v in x:
                anda(v, chave)
        elif isinstance(x, str):
            for u in re.findall(r"https?://[^\s\"'<>)\]]+", x):
                achados.append((0 if "audio" in chave or re.search(r"\.(wav|mp3|m4a|ogg)(\?|$)", u, re.I) else 1 if "url" in chave else 2, u))
    anda(d)
    achados.sort(key=lambda a: a[0])
    return achados[0][1] if achados and achados[0][0] < 2 else None


def _achar_urls_imagem(d):
    """09/12 (ferramenta Imagem): os endereços das imagens do create_image, em ordem, sem repetir (links de prévia/miniatura saem)"""
    achados = []

    def anda(x, chave=""):
        if isinstance(x, dict):
            for k, v in x.items():
                anda(v, str(k).lower())
        elif isinstance(x, list):
            for v in x:
                anda(v, chave)
        elif isinstance(x, str):
            for u in re.findall(r"https?://[^\s\"'<>)\]]+", x):
                if re.search(r"thumb|preview|small", chave):
                    continue
                if re.search(r"\.(png|jpe?g|webp)(\?|$)", u, re.I) or "url" in chave or "image" in chave:
                    achados.append(u)
    anda(d)
    return list(dict.fromkeys(achados))


def _itens(d):
    if isinstance(d, list):
        return d
    if isinstance(d, dict):
        for k in ("items", "data", "list", "voices"):
            if isinstance(d.get(k), list):
                return d[k]
    return []


_MCPS = {}


def _mcp(url, espera):
    """uma conexão por endereço (as várias "HeyGen(...)" do mesmo trabalho usam a mesma sessão)"""
    if url not in _MCPS:
        _MCPS[url] = Mcp(url, espera)
    return _MCPS[url]


class HeyGen:
    def __init__(self, base=None, chave=None, espera=1.0):
        # base antiga ("https://api.heygen.com") ou vazia = o MCP de verdade; testes passam o MCP de mentira
        self.base = MCP_URL if (not base or "api.heygen.com" in base or base == API) else base.rstrip("/")
        self.espera = espera
        self.m = _mcp(self.base, espera)

    def h(self, extra=None):
        """compatibilidade: o MCP não usa cabeçalho de chave (quem chamava requests direto precisa usar os métodos)"""
        h = {"User-Agent": UA, "Accept": "application/json"}
        h.update(extra or {})
        return h

    def pedido(self, metodo, caminho, tentativas=3, **kw):
        """compatibilidade com os caminhos da API antiga que ainda aparecem no acoes.py (só consultas)"""
        m = re.match(r"^/v3/lipsyncs/([\w-]+)$", caminho)
        if m:
            return self.ver(m.group(1))
        m = re.match(r"^/v3/video-translations/([\w-]+)$", caminho)
        if m:
            return self.ver_traducao(m.group(1))
        if caminho.startswith("/v3/lipsyncs"):
            return {"data": self.listar()}
        raise RuntimeError(f"o Duck não sabe fazer {metodo} {caminho} pelo MCP do HeyGen")

    # ---- arquivos ----
    def subir(self, arq, tipo):
        """sobe um arquivo e espera o HeyGen aceitar. Devolve o asset_id."""
        tam = os.path.getsize(arq)
        if tam > LIMITE_ARQUIVO:
            raise RuntimeError(f"arquivo grande demais para o HeyGen ({tam // (1024 * 1024)} MB; o máximo é 200 MB)")
        nome = os.path.basename(arq)
        ultimo = None
        for k in range(3):
            try:
                d = self.m.call("create_asset_upload_batch", {"files": [{"filename": nome, "content_type": tipo, "size_bytes": tam}],
                                                              "title": "Duck " + nome[:60]})
                item = (d.get("items") or [{}])[0]
                aid, url = item.get("asset_id"), item.get("upload_url")
                if not aid or not url:
                    raise RuntimeError("o HeyGen não deu o endereço de envio: " + json.dumps(d, ensure_ascii=False)[:200])
                with open(arq, "rb") as f:
                    r = requests.put(url, data=f, headers=item.get("upload_headers") or {"Content-Type": tipo}, timeout=1200)
                if r.status_code not in (200, 201, 204):
                    raise Incerto(f"o envio do arquivo falhou ({r.status_code})")
                self.m.call("complete_asset_batch", {"batchId": d["batch_id"]})
                fim = time.time() + 600
                while True:
                    b = self.m.call("get_asset_batch", {"batchId": d["batch_id"]})
                    it = (b.get("items") or [{}])[0]
                    st = str(it.get("status") or b.get("status") or "").lower()
                    if st == "completed":
                        return it.get("video_id") or it.get("asset_id") or aid
                    if st == "failed":
                        raise RuntimeError(f"o HeyGen não aceitou o arquivo {nome} ({it.get('error') or 'falhou'})")
                    if time.time() > fim:
                        raise RuntimeError(f"o HeyGen demorou demais para aceitar o arquivo {nome}")
                    time.sleep(2 * self.espera)
            except (Incerto, requests.ConnectionError, requests.Timeout) as e:
                ultimo = e
                if k == 2:
                    raise Incerto(f"não consegui enviar {nome} ao HeyGen ({e})")
                time.sleep(5 * (k + 1) * self.espera)
        raise Incerto(f"não consegui enviar {nome} ao HeyGen ({ultimo})")

    def apagar(self, asset_id):
        """apaga um arquivo enviado (não mexe em nenhum vídeo pronto)"""
        return self.m.call("delete_asset", {"assetId": asset_id})

    # ---- lipsync ----
    def listar(self, limite=50):
        return _itens(self.m.call("list_lipsyncs", {"limit": limite}))

    def achar(self, titulo):
        """procura nos pedidos recentes um com este título (o mais novo que não falhou)"""
        for it in self.listar(50):
            if isinstance(it, dict) and it.get("title") == titulo and str(it.get("status", "")).lower() != "failed":
                return it.get("id") or it.get("lipsync_id")
        return None

    def criar(self, video_id, audio_id, modo, titulo):
        """pede o lipsync UMA vez. Sem resposta clara: confere na lista antes de qualquer outra coisa."""
        args = {"video": {"type": "asset_id", "asset_id": video_id}, "audio": {"type": "asset_id", "asset_id": audio_id},
                "mode": modo, "title": titulo, "enableDynamicDuration": False, "keepTheSameFormat": True,
                "enableCaption": False, "enableWatermark": False}
        for vez in range(2):
            try:
                d = self.m.call("create_lipsync", args, tentativas=1)   # 1 tentativa: repetir poderia cobrar 2 vezes
                lid = d.get("lipsync_id") or d.get("id") if isinstance(d, dict) else None
                if lid:
                    return lid
                raise Incerto("o HeyGen não devolveu o número do pedido")
            except Incerto as e:
                # pode ter chegado: confere 3 vezes (o HeyGen pode demorar a listar)
                for k in range(3):
                    time.sleep((5, 10, 20)[k] * self.espera)
                    try:
                        achado = self.achar(titulo)
                    except Exception:  # noqa: BLE001
                        achado = None
                    if achado:
                        return achado
                # revisão 19/10 (dinheiro): só pede de novo se o pedido com certeza NÃO saiu do PC (não conectou)
                if vez == 1 or not e.nao_saiu:
                    raise RuntimeError(f"o HeyGen não respondeu ao pedido ({e}). Antes de tentar de novo, veja no site do HeyGen se \"{titulo}\" já está lá.")
        raise RuntimeError("não consegui pedir ao HeyGen")

    def ver(self, lid):
        return self.m.call("get_lipsync", {"lipsyncId": lid})

    # ---- tradução de vídeo (Right Click) ----
    def achar_traducao(self, titulo):
        try:
            for it in _itens(self.m.call("list_video_translations", {"limit": 50})):
                if isinstance(it, dict) and it.get("title") == titulo and str(it.get("status", "")).lower() != "failed":
                    return it.get("id") or it.get("video_translation_id")
        except Exception:  # noqa: BLE001
            pass
        return None

    def traduzir(self, asset_id, idioma, titulo, modo="precision", **extra):
        """pede a tradução UMA vez (mesmos cuidados do criar). Devolve o id da tradução."""
        args = {"video": {"type": "asset_id", "asset_id": asset_id}, "outputLanguages": [idioma], "mode": modo,
                "title": titulo, "keepTheSameFormat": True}
        args.update(extra)
        try:
            d = self.m.call("create_video_translation", args, tentativas=1)
        except Incerto as e:
            for k in range(3):
                time.sleep((5, 10, 20)[k] * self.espera)
                achado = self.achar_traducao(titulo)
                if achado:
                    return achado
            raise RuntimeError(f"o HeyGen não respondeu ao pedido ({e}). Antes de tentar de novo, veja no site do HeyGen se \"{titulo}\" já está lá.")
        ids = (d.get("video_translation_ids") or [d.get("video_translation_id") or d.get("id")]) if isinstance(d, dict) else []
        ids = [i for i in ids if i]
        if not ids:
            raise RuntimeError("o HeyGen não devolveu o número da tradução: " + json.dumps(d, ensure_ascii=False)[:200])
        return ids[0]

    def ver_traducao(self, tid):
        return self.m.call("get_video_translation", {"videoTranslationId": tid})

    # ---- voz (AI Studio) ----
    def vozes(self, tipo="public", idioma=None, paginas=6):
        out, token = [], None
        for _ in range(paginas):
            args = {"type": tipo, "limit": 20}
            if idioma:
                args["language"] = idioma
            if token:
                args["token"] = token
            d = self.m.call("list_voices", args)
            out += _itens(d)
            token = d.get("next_token") if isinstance(d, dict) and d.get("has_more") else None
            if not token:
                break
        return out

    def falar(self, texto, voz, velocidade=1.0, idioma=None):
        """gera a fala (gasta a cota de voz do plano) e devolve o endereço do áudio. UMA chamada, sem repetir sozinho.
        09/12 (erro real: "não devolveu o áudio"): a versão SEM player (o create_speech é feito para chat), idioma só se vier
        (sem ele o HeyGen descobre pelo texto; antes ia "pt" até em texto em inglês), velocidade 0,75-1,25 (o limite deles) e o
        endereço é procurado em qualquer lugar da resposta."""
        args = {"text": texto, "voiceId": voz, "speed": max(0.75, min(1.25, float(velocidade)))}
        if idioma:
            args["language"] = idioma
        d = self.m.call("create_speech_without_player", args, tentativas=1)
        url = _achar_url_audio(d)
        if not url:
            raise RuntimeError("o HeyGen não devolveu o áudio (resposta: " + json.dumps(d, ensure_ascii=False)[:300] + ")")
        return url

    def criar_imagem(self, prompt, modelo, n=1, proporcao=None, refs=None, chave=None):
        """09/12 (ferramenta Imagem): gera 1-4 imagens (gasta créditos do HeyGen; falha não é cobrada). UMA chamada, sem repetir
        sozinho; `chave` = idempotencyKey (a mesma chave repetida devolve o resultado antigo em vez de gerar de novo).
        refs = asset_ids já enviados (subir(arq, "image/png")). → lista de endereços das imagens."""
        args = {"model": modelo, "prompt": prompt, "idempotencyKey": chave or uuid.uuid4().hex, "numImages": max(1, min(4, int(n or 1)))}
        if proporcao:
            args["aspectRatio"] = proporcao
        if refs:
            args["referenceImages"] = [{"type": "asset_id", "asset_id": a} for a in refs]
        d = self.m.call("create_image", args, tentativas=1)
        urls = _achar_urls_imagem(d)
        if not urls:
            raise RuntimeError("o HeyGen não devolveu a imagem (resposta: " + json.dumps(d, ensure_ascii=False)[:300] + ")")
        return urls

    def usuario(self):
        return self.m.call("get_current_user", {})

    def baixar(self, url, destino):
        ultimo = None
        for k in range(4):
            try:
                with requests.get(url, stream=True, timeout=(30, 300), headers={"User-Agent": UA}) as d:
                    d.raise_for_status()
                    with open(destino + ".part", "wb") as f:
                        for pedaco in d.iter_content(1 << 20):
                            f.write(pedaco)
                if os.path.getsize(destino + ".part") <= 0:
                    raise RuntimeError("arquivo vazio")
                os.replace(destino + ".part", destino)
                return destino
            except Exception as e:  # noqa: BLE001
                ultimo = e
                time.sleep(5 * (k + 1) * self.espera)
        raise RuntimeError(f"o vídeo ficou pronto no HeyGen, mas não consegui baixar ({ultimo}). Ele está no site deles.")


def creditos(u):
    """get_current_user → créditos que sobram (None se não der para saber)"""
    try:
        cred = ((u or {}).get("subscription") or {}).get("credits") or {}
        vals = [v.get("remaining") for v in cred.values() if isinstance(v, dict) and v.get("remaining") is not None]
        return int(sum(float(x) for x in vals)) if vals else None
    except (TypeError, ValueError, AttributeError):
        return None


# ---------------- arquivos ----------------
def assinatura(bloco, modo):
    # 17/10 (revisão): o áudio entra SEM o nome do arquivo — o WAV exportado pelo Premiere tem nome novo a cada vez,
    # e com ele a retomada nunca achava o pedido antigo (pagava de novo)
    # 19/10: sem o inSec (mudava ao selecionar outro trecho → pagava de novo); o que é DITO entra pela comparação do
    # volume (lipsync.chave_estado): trocar a locução com o mesmo tempo vira pedido novo (antes trazia o vídeo velho)
    pecas = [dict(p, audios=[{k: v for k, v in a.items() if k not in ("src", "inSec")} for a in p.get("audios") or []]) for p in bloco["pieces"]]
    base = json.dumps({"m": modo, "p": pecas}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:10]


def ajustar(ffmpeg, entrada, saida, fps, frames, size=None):
    """deixa o vídeo devolvido com o número EXATO de quadros e o tamanho do bloco (sem áudio: o som fica o
    da timeline). Assim cada trecho volta certinho para o lugar dele."""
    vf = f"fps={fps}"
    if size and size.get("w") and size.get("h"):
        W, H = int(size["w"]), int(size["h"])
        vf += f",scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1"
    vf += ",tpad=stop_mode=clone:stop=-1"
    LS.run([ffmpeg, "-y", "-v", "error", "-i", entrada, "-an", "-vf", vf, "-frames:v", str(int(frames)),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p", "-r", str(fps), saida])
    return saida


def nome_seguro(s):
    return "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in s)[:40].strip() or "clipe"


def ler_estado(arq):
    try:
        with open(arq, encoding="utf-8") as f:
            e = json.load(f)
        agora = time.time()
        return {k: v for k, v in e.items() if agora - v.get("t", 0) < 3 * 24 * 3600}
    except (OSError, ValueError):
        return {}


def gravar_estado(arq, estado, apagar=None):
    try:
        # 30/10 (revisão de dinheiro): junta com o que está no disco — antes um trabalho gravava por cima e apagava o pedido
        # (pago) que outro tinha anotado; aí rodar de novo pedia aquele bloco outra vez
        disco = ler_estado(arq)
        disco.update(estado)
        if apagar:
            disco.pop(apagar, None)
        with open(arq + ".tmp", "w", encoding="utf-8") as f:
            json.dump(disco, f, ensure_ascii=False)
        os.replace(arq + ".tmp", arq)
    except OSError:
        pass


# 30/10 (revisão de dinheiro): UM HeyGen por vez na mesma pasta. Caso real: o Premiere fechou com o heygen.py ainda vivo
# e ele rodou de novo — os dois liam o estado uma vez só, usavam a mesma pasta heygen\ (bloco0_video.mp4…) e um apagava
# o estado do outro → bloco pedido (e pago) duas vezes. A trava é do Windows (msvcrt.locking): solta sozinha se o
# programa morrer, então nunca fica presa. O arquivo guarda o número do programa (PID) só para a mensagem.
TRAVA_POS = 64   # o byte travado fica depois do PID (o outro programa consegue ler o PID)


class JaRodando(RuntimeError):
    pass


def pegar_trava(arq):
    """devolve o arquivo aberto (a trava vale enquanto ele estiver aberto) ou levanta JaRodando"""
    os.makedirs(os.path.dirname(os.path.abspath(arq)), exist_ok=True)
    f = open(arq, "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(TRAVA_POS)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        pid = ""
        try:
            with open(arq, "rb", buffering=0) as g:   # sem buffer: lê só os 20 bytes (ler 8 KB esbarraria no byte travado)
                pid = g.read(20).decode("ascii", "ignore").strip()
        except OSError:
            pass
        raise JaRodando("já tem um Lipsync do HeyGen rodando neste PC" + (f" (programa {pid})" if pid else "") +
                        " — provavelmente de antes de o Premiere fechar. Espere ele terminar (pode levar até 2 h) e rode de novo "
                        "com a mesma seleção: o Duck retoma o que ele já pediu, sem pagar de novo.")
    try:
        f.truncate(0)
        f.write(str(os.getpid()).encode())
        f.flush()
    except OSError:
        pass
    return f


def soltar_trava(f):
    if not f:
        return
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(TRAVA_POS)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
    try:
        f.close()
    except OSError:
        pass


# ---------------- o trabalho ----------------
def main(job_path):
    with open(job_path, encoding="utf-8") as f:
        job = json.load(f)
    res = {"ok": False, "blocks": []}
    trava = None
    try:
        chaves()   # sem login: para já, com o recado certo (nada é enviado)
        ffmpeg = LS.find_ffmpeg(job.get("ffmpeg"))
        if not ffmpeg:
            raise RuntimeError("não achei o ffmpeg")
        base, espera = job.get("api") or None, float(job.get("espera", 1) or 1)
        # revisão de segurança 20/10: o login (Bearer) só vai para o HeyGen de verdade ou para um servidor de teste NESTE PC
        if base and not re.match(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?(/|$)", str(base)) and not os.environ.get("DUCK_HEYGEN_TESTE"):
            base = None
        modo = "speed" if job.get("modo") == "speed" else "precision"
        work, out_dir = job["work_dir"], job["out_dir"]
        os.makedirs(work, exist_ok=True)
        os.makedirs(out_dir, exist_ok=True)
        arq_estado = job.get("estado") or os.path.join(work, "heygen-estado.json")
        trava = pegar_trava(arq_estado + ".trava")   # 30/10: outro heygen.py vivo nesta pasta → para aqui (nada enviado)
        estado = ler_estado(arq_estado)
        blocos = job["blocks"]
        n = len(blocos)
        andando = {}                    # índice do bloco → {lid, sig, res, nome, frames, tent, titulo}
        t0 = time.time()
        hg = HeyGen(base, None, espera)
        # cancelado por ele (23/10, ver LS.cancelou): o bloco que já foi pago antes (retomada) continua sendo esperado;
        # só o que ainda NÃO foi pedido deixa de ir (e conta como "não enviado")
        parou, nao_enviados = False, 0

        # 1) prepara, sobe e pede cada bloco (ou retoma o pedido que já existia)
        for i, b in enumerate(blocos):
            r = {"index": b["index"], "ok": False, "file": "", "error": ""}
            res["blocks"].append(r)
            frames = sum(int(p["frames"]) for p in b["pieces"])
            fps_n = LS.fps_value(job["fps"])
            env = [v for p in b["pieces"] for v in LS.audio_envelope(ffmpeg, p, int(p["frames"]) / fps_n)]
            sig = LS.chave_estado(estado, assinatura(b, modo), env)
            titulo = f"Duck {sig} bloco {b['index'] + 1}"
            e = estado.get(sig) or {}
            if not e.get("lid") and not e.get("file"):
                # 30/10: relê o disco antes de pedir este bloco (antes o estado era lido uma vez só, no começo)
                e = ler_estado(arq_estado).get(sig) or e
                if e:
                    estado[sig] = e
            try:
                if e.get("file") and os.path.exists(e["file"]):
                    r.update(ok=True, file=e["file"], lipsync_id=e.get("lid", ""), retomado=True)
                    continue
                if e.get("lid"):
                    andando[b["index"]] = dict(lid=e["lid"], sig=sig, res=r, nome=b["name"], frames=frames, tent=e.get("tent", 1), titulo=titulo)
                    r["lipsync_id"], r["retomado"] = e["lid"], True
                    continue
                if parou or LS.cancelou(job):
                    parou = True
                    r["error"] = "não enviado (cancelado)"
                    nao_enviados += 1
                    continue
                say(job, "preparando", f"Preparando o bloco {i + 1} de {n}…", 0.02 + 0.2 * i / n, -1, i)
                vid, aud = LS.prepare(ffmpeg, b, job["fps"], work, job.get("size"))
                try:
                    # já existe um pedido igual (de uma tentativa anterior)? usa ele, não paga de novo
                    lid = hg.achar(titulo)
                    if not lid:
                        say(job, "enviando", f"Enviando o bloco {i + 1} de {n} para o HeyGen…", 0.05 + 0.2 * i / n, -1, i)
                        va = hg.subir(vid, "video/mp4")
                        aa = hg.subir(aud, "audio/mpeg")
                        if not LS.cancelou(job):   # o envio dos arquivos é grátis; criar o pedido é o que cobra
                            lid = hg.criar(va, aa, modo, titulo)
                except Recusa as x:
                    raise RuntimeError(f"o HeyGen recusou o pedido na sua conta ({x})")
                if not lid:   # só chega aqui sem pedido se ele cancelou bem antes do create_lipsync
                    parou = True
                    r["error"] = "não enviado (cancelado)"
                    nao_enviados += 1
                    continue
                andando[b["index"]] = dict(lid=lid, sig=sig, res=r, nome=b["name"], frames=frames, tent=1, titulo=titulo)
                r["lipsync_id"] = lid
                estado[sig] = {"lid": lid, "t": time.time(), "tent": 1, "env": env}
                gravar_estado(arq_estado, estado)
            except Exception as x:  # noqa: BLE001 — um bloco com erro não para os outros
                r["error"] = str(x)
                if "recusou o pedido na sua conta" in str(x) or "Conecte" in str(x) or "recusou a conexão" in str(x):
                    for q in blocos[i + 1:]:
                        res["blocks"].append({"index": q["index"], "ok": False, "file": "", "error": "não enviado: " + str(x)})
                    break

        # 2) espera ficar pronto, baixa e ajusta
        limite = float(job.get("limite_min", 120)) * 60
        while andando and time.time() - t0 < limite:
            if LS.cancelou(job):   # para de esperar: os pedidos continuam no HeyGen e no heygen-estado.json (retomáveis)
                parou = True
                break
            prontos = n - len(andando)
            gasto = time.time() - t0
            say(job, "gerando", f"O HeyGen está gerando… {prontos} de {n} prontos", min(0.95, 0.25 + 0.7 * prontos / max(1, n)),
                gasto / prontos * len(andando) if prontos else -1, prontos)
            for idx, s in list(andando.items()):
                try:
                    d = hg.ver(s["lid"])
                    s["recusas"] = 0
                except Recusa as x:
                    # 30/10 (revisão de dinheiro): na CONSULTA, 429 (muitas perguntas) ou uma mensagem com plan/balance/credits
                    # não quer dizer que o pedido (já pago) morreu. Antes o bloco saía da espera na hora. Agora pergunta de
                    # novo na próxima volta; desiste só depois de várias seguidas (e o pedido continua retomável).
                    s["recusas"] = s.get("recusas", 0) + 1
                    if s["recusas"] < RECUSAS_CONSULTA:
                        continue
                    andando.pop(idx)
                    s["res"]["error"] = (f"o HeyGen recusou consultar o pedido {RECUSAS_CONSULTA} vezes seguidas ({x}). Ele continua lá "
                                         "(já cobrado): rode de novo com a mesma seleção que o Duck retoma sem pagar de novo")
                    continue
                except Exception as x:  # noqa: BLE001 — internet oscilou: pergunta de novo na próxima volta
                    # (revisão 20/10) login vencido/recusado não melhora esperando: para já, com o recado (o pedido continua
                    # no HeyGen; rodar de novo depois de conectar retoma sem pagar de novo)
                    if re.search(r"(?i)conecte|recusou a conex", str(x)):
                        andando.pop(idx)
                        s["res"]["error"] = str(x)
                    continue
                st = str(d.get("status", "")).lower()
                if st == "completed" and d.get("video_url"):
                    try:
                        say(job, "baixando", f"Baixando {prontos + 1} de {n}…", min(0.96, 0.25 + 0.7 * prontos / max(1, n)), -1, prontos)
                        bruto = hg.baixar(d["video_url"], os.path.join(work, f"heygen_{s['sig']}.mp4"))
                        final = os.path.join(out_dir, f"{nome_seguro(s['nome'])} - heygen {time.strftime('%H%M%S')}-{idx}.mp4")
                        ajustar(ffmpeg, bruto, final, job["fps"], s["frames"], job.get("size"))
                        s["res"].update(ok=True, file=final)
                        estado[s["sig"]] = dict(estado.get(s["sig"], {}), file=final, t=time.time())
                        gravar_estado(arq_estado, estado)
                    except Exception as x:  # noqa: BLE001
                        s["res"]["error"] = str(x)
                    andando.pop(idx)
                elif st == "failed":
                    msg = d.get("failure_message") or "falhou"
                    # falhou sozinho: tenta UMA vez de novo (pedido novo, título novo, mesma seleção)
                    if s["tent"] < 2 and not LS.cancelou(job):
                        s["tent"] = 2
                        try:
                            b = next(x for x in blocos if x["index"] == idx)
                            vid, aud = LS.prepare(ffmpeg, b, job["fps"], work, job.get("size"))
                            titulo2 = s["titulo"] + " t2"
                            lid = hg.achar(titulo2) or hg.criar(hg.subir(vid, "video/mp4"), hg.subir(aud, "audio/mpeg"), modo, titulo2)
                            s["lid"] = lid
                            s["res"]["lipsync_id"], s["res"]["tentativas"] = lid, 2
                            estado[s["sig"]] = dict(estado.get(s["sig"], {}), lid=lid, t=time.time(), tent=2)
                            gravar_estado(arq_estado, estado)
                            continue
                        except Exception as x:  # noqa: BLE001
                            msg += f"; a 2ª tentativa também falhou ({x})"
                    andando.pop(idx)
                    estado.pop(s["sig"], None)   # falhou: na próxima vez pode pedir de novo
                    gravar_estado(arq_estado, estado, apagar=s["sig"])
                    s["res"]["error"] = f"o HeyGen não conseguiu gerar ({msg})" + (", mesmo tentando 2 vezes" if s["tent"] >= 2 else "")
            if andando:
                time.sleep(float(job.get("intervalo", 10)))
        for s in andando.values():
            s["res"]["error"] = ("cancelado: o pedido continua no HeyGen (já cobrado); rode de novo com a mesma seleção que o Duck retoma sem pagar de novo"
                                 if parou else "demorou demais no HeyGen (o pedido continua lá: rode de novo com a mesma seleção que o Duck retoma)")
        res["ok"] = any(b.get("ok") for b in res["blocks"])
        if parou:
            res["cancelado"] = True
            res["mensagem"] = LS.resumo_cancelado(sum(1 for b in res["blocks"] if b.get("ok")), len(andando), nao_enviados, "HeyGen", retoma=True)
        if not res["ok"]:
            erros = [b["error"] for b in res["blocks"] if b.get("error")]
            res["erro"] = erros[0] if erros else "o HeyGen não devolveu nenhum vídeo"
    except Exception as e:  # noqa: BLE001
        res["erro"] = str(e)
    finally:
        soltar_trava(trava)
        with open(job["result"], "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False)
        if res.get("cancelado"):
            say(job, "cancelado", res["mensagem"])
        elif res.get("ok"):
            say(job, "fim", "Pronto", 1)
        else:
            say(job, "erro", res.get("erro", "falhou"))


if __name__ == "__main__":
    main(sys.argv[1])
