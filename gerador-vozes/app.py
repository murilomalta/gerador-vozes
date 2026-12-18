"""Gerador de Vozes D1 - gera as falas de um roteiro pelo HeyGen (modelo próprio dele desde 11/2026) ou pelo ElevenLabs direto.

Fluxo: cola o roteiro -> o app sugere uma voz da biblioteca MiniMax D1 para cada
personagem -> voce troca/anexa o que quiser -> clica Gerar. So gasta credito no
clique em Gerar. Abra pelo abrir.vbs (sem janela preta; abre em janela de app em http://127.0.0.1:8780).
O servidor se desliga sozinho quando a janela fecha (so com --sai-ao-fechar, que o abrir.vbs usa).
"""
import os
import sys
import time


def _pasta_log():
    """instalado pelo Duck Manager: o log fica nos dados do usuário (%APPDATA%\\Duck\\gerador-vozes); senão, na pasta do app"""
    aqui = os.path.dirname(os.path.abspath(__file__))
    if os.path.exists(os.path.join(aqui, "..", "assets", "heygen.py")) and os.environ.get("APPDATA"):
        p = os.path.join(os.environ["APPDATA"], "Duck", "gerador-vozes")
        os.makedirs(p, exist_ok=True)
        return p
    return aqui


def _erro_fatal(tipo, valor, tb):
    """Sem janela preta nao ha onde ver o erro: grava em app.log e mostra uma caixa de aviso do Windows."""
    import traceback
    texto = "".join(traceback.format_exception(tipo, valor, tb))
    try:
        with open(os.path.join(_pasta_log(), "app.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + texto + "\n")
    except OSError:
        pass
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, f"O Gerador de Vozes não conseguiu abrir.\n\n{valor}\n\n(detalhes em {os.path.join(_pasta_log(), 'app.log')})",
                                         "Gerador de Vozes D1", 0x10)
    except Exception:
        pass


if __name__ == "__main__":   # só quando o app abre de verdade (testes que importam o app não mostram caixa)
    sys.excepthook = _erro_fatal
if sys.stdout is None:   # pythonw (sem janela): print() vai para o log em vez de sumir/quebrar
    sys.stdout = sys.stderr = open(os.path.join(_pasta_log(), "app.log"), "a",
                                   encoding="utf-8", buffering=1)

import base64
import csv
import hashlib
import shutil
import json
import os
import pathlib
import re
import subprocess
import threading
import time
import unicodedata
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import sys

import requests

APP = pathlib.Path(__file__).resolve().parent
# Instalado pelo Duck Manager = a pasta "assets" do Duck vem junto, ao lado. Na pasta de trabalho do Murilo, não.
INSTALADO = (APP.parent / "assets" / "heygen.py").exists()


def _achar_assets():
    """assets do Duck (heygen.py + login_cifrado.py): do pacote instalado, da pasta de trabalho ou do Right Click"""
    for p in (APP.parent / "assets", APP.parent.parent / "duck-plugin" / "assets",   # pacote | pasta de trabalho

              pathlib.Path(os.environ.get("LOCALAPPDATA", ""), "DuckRightClick", "assets")):
        if (p / "heygen.py").exists():
            return p
    raise RuntimeError("não achei os arquivos do Duck (assets\\heygen.py). Reinstale o Gerador de Vozes pelo Duck Manager.")


# HeyGen pela conexao de QUEM ESTA USANDO (Duck Manager > Conexoes > HeyGen, guardada cifrada no Windows dele), sem chave
DUCK_ASSETS = _achar_assets()
sys.path.insert(0, str(DUCK_ASSETS))
import heygen as HG  # noqa: E402


def _documentos():
    try:   # a pasta Documentos de verdade (pode estar no OneDrive ou em outro disco)
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
            return pathlib.Path(buf.value)
    except Exception:
        pass
    return pathlib.Path.home() / "Documents"


# dados de cada usuário (vozes clonadas na conta HeyGen DELE, escolhas, anexos pessoais) e onde os projetos ficam
DADOS = pathlib.Path(os.environ.get("APPDATA", str(APP)), "Duck", "gerador-vozes") if INSTALADO else APP
SAIDA = _documentos() / "Gerador de Vozes D1" if INSTALADO else APP / "saida"
if os.environ.get("GERADOR_VOZES_SAIDA"):   # só para testes (simular outro PC sem mexer nos Documentos de ninguém)
    SAIDA = pathlib.Path(os.environ["GERADOR_VOZES_SAIDA"])
DADOS.mkdir(parents=True, exist_ok=True)
ANEXOS = DADOS / "anexos"                # vozes pessoais (quando a biblioteca da equipe não está no PC)
CLONES = DADOS / "clones_heygen.json"    # voz da biblioteca/anexo -> voice_id no HeyGen (da conta de quem usa)
CONFIG = DADOS / "config.json"           # pasta da biblioteca, pastas escolhidas, vozes da equipe aceitas
POOL_ARQ = DADOS / "vozes_a_disposicao.json"
EQUIPE = "Vozes da equipe"               # subpasta da biblioteca onde entram as vozes que alguém anexa
AUDIO_EXT = (".mp3", ".wav", ".m4a", ".flac")
# na hora de anexar uma voz também vale vídeo e outros áudios: o ffmpeg tira só o som e vira .mp3
CONVERTE_EXT = (".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".wmv", ".mts", ".3gp",
                ".ogg", ".opus", ".aac", ".wma", ".aif", ".aiff", ".amr", ".mp2", ".mpga")
# biblioteca da equipe no Google Drive (mesmo jeito no PC de todo mundo; a letra do disco muda)
_LIB_BASES = [r"Google Drive", r"Meu Drive", r"My Drive", r"Drives compartilhados", r"Shared drives", r""]
# 08/11/2026: a pasta foi movida para "Uteis D1\+\ARQUIVO" (o endereço antigo continua valendo: um PC que ainda não
# sincronizou a mudança também acha)
_LIB_SUB = [r"Duck Video Editting\DPP 4.0\Vozes D1", r"Duck Video Editting\DPP 4.0\Uteis D1\+\ARQUIVO\Vozes D1"]
_LIB_REL = [(b + "\\" + s) if b else s for s in _LIB_SUB for b in _LIB_BASES]


def config():
    c = ler_json(CONFIG, {})
    c.setdefault("biblioteca", "")
    c.setdefault("pastas", None)      # None = ainda não escolheu (Murilo na pasta de trabalho: todas)
    c.setdefault("aceitas", [])       # vozes da equipe que ele escolheu usar
    return c


def salvar_config(c):
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(CONFIG)


_BIB_CACHE = {"t": 0.0, "p": None}


def biblioteca():
    """pasta raiz da biblioteca (a escolhida, ou achada sozinha no Google Drive), ou None. Guardada por 30 s
    (procurar em todos os discos a cada áudio tocado seria lento)."""
    if time.time() - _BIB_CACHE["t"] < (30 if _BIB_CACHE["p"] else 300):   # não achou: procura de novo só a cada 5 min
        return _BIB_CACHE["p"]
    _BIB_CACHE.update(t=time.time(), p=_procurar_biblioteca())
    return _BIB_CACHE["p"]


def _procurar_biblioteca():
    c = config()
    if c["biblioteca"] and pathlib.Path(c["biblioteca"]).is_dir():
        return pathlib.Path(c["biblioteca"])
    import ctypes
    import string
    for letra in string.ascii_uppercase:
        raiz = pathlib.Path(f"{letra}:\\")
        # só discos do PC (2 removível, 3 fixo; o Google Drive aparece como fixo): disco de rede desconectado
        # travaria a procura por vários segundos
        if ctypes.windll.kernel32.GetDriveTypeW(f"{letra}:\\") not in (2, 3):
            continue
        for rel in _LIB_REL:
            p = raiz / rel
            try:
                if p.is_dir():
                    return p
            except OSError:
                continue
    velha = APP.parent / "minimax-backup" / "originais"   # biblioteca antiga (só existe na pasta de trabalho do Murilo)
    return velha if velha.is_dir() else None


def nome_usuario():
    return config().get("nome") or os.environ.get("USERNAME", "") or "alguém"
API = "https://api.heygen.com"
# porta 8780 (a versão antiga, com janela preta, usava a 8765: assim as duas nunca se confundem); testes usam --porta=
PORTA = next((int(a.split("=")[1]) for a in sys.argv if a.startswith("--porta=")), 8780)
SAI_AO_FECHAR = "--sai-ao-fechar" in sys.argv
# 10 min sem sinal de vida = desliga (janela minimizada pode "congelar" a pagina; o aviso de fechar cobre o caso normal)
TIMEOUT_VIVO = next((float(a.split("=")[1]) for a in sys.argv if a.startswith("--timeout=")), 600.0)
GRACE_FECHAR = next((float(a.split("=")[1]) for a in sys.argv if a.startswith("--grace=")), 6.0)
VIVO = {"inicio": time.time(), "ultimo": 0.0, "fechando": None, "visto": False}
JANELAS = {}   # id da janela -> hora do último sinal (17/12/2026: com 2 janelas, fechar uma desligava o servidor da outra)


def outra_janela_viva(sem_id, agora=None):
    agora = time.time() if agora is None else agora
    return any(agora - t < 35 for j, t in list(JANELAS.items()) if j != sem_id)
def _achar_ffmpeg():
    """PATH, a base do Duck (24/11/2026: o Duck Manager instala sozinha junto com o Gerador), winget e os de outros programas"""
    p = shutil.which("ffmpeg")
    if p:
        return pathlib.Path(p)
    loc = pathlib.Path(os.environ.get("LOCALAPPDATA", ""))
    base = loc / "DuckBase" / "ffmpeg" / "bin" / "ffmpeg.exe"
    if base.exists() and base.with_name("ffprobe.exe").exists():
        return base
    for padrao in ("Microsoft/WinGet/Packages/Gyan.FFmpeg_*/ffmpeg-*/bin/ffmpeg.exe",
                   "Microsoft/WinGet/Packages/*FFmpeg*/**/ffmpeg.exe",
                   "UniversalMediaDownloader/engines/ffmpeg/bin/ffmpeg.exe",
                   "UniversalMediaDownloader/engines/ffmpeg/ffmpeg.exe",
                   "DuckTraducaoGIH/**/ffmpeg.exe"):
        for achado in loc.glob(padrao):
            if achado.with_name("ffprobe.exe").exists():
                return achado
    return None


FFMPEG = _achar_ffmpeg()
# o app roda escondido (pythonw): sem isto cada ffmpeg/ffprobe/whisper abriria uma janela preta piscando
SEM_JANELA = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def chave():
    """True se o HeyGen esta conectado no Duck Manager"""
    try:
        return HG.conectado()
    except Exception:
        return False


def sem_acento(s):
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn").lower()


def ler_json(p, padrao):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return padrao


# ---------------------------------------------------------------- biblioteca
def pastas_biblioteca(raiz):
    try:
        return sorted(p.name for p in raiz.iterdir() if p.is_dir() and not p.name.startswith("."))
    except OSError:
        return []


def _ficha_antiga(raiz):
    """biblioteca antiga (minimax-backup, só no PC do Murilo): as fichas vinham da planilha"""
    base = raiz.parent
    analise, info = ler_json(base / "analise_vozes.json", {}), {}
    indice = base / "indice_vozes_organizado.csv"
    if indice.exists():
        with open(indice, encoding="utf-8-sig") as f:
            for l in csv.DictReader(f, delimiter=";"):
                info[l["arquivo"]] = l

    def ficha(p):
        i, a = info.get(p.name, {}), analise.get(p.name) or {}
        desc, tom = i.get("descrição", ""), a.get("tom_hz")
        return {"nome": p.stem, "quem": i.get("quem é", ""), "descricao": desc, "medido": i.get("medido no áudio", ""),
                "genero": "f" if desc.startswith("Mulher") else "m" if desc.startswith("Homem") else ("f" if tom and tom > 165 else "m" if tom else "?"),
                "duracao": a.get("duracao_s") or 0, "estudio": "estúdio" in i.get("medido no áudio", "")}
    return ficha


def carregar_biblioteca(todas_as_pastas=False):
    """Lista as vozes da biblioteca (só das pastas que ele escolheu), com a ficha de cada uma (nome, quem é,
    descrição, gênero). Vozes que OUTRO editor anexou e ele ainda não escolheu usar vêm marcadas como 'nova'."""
    raiz, c = biblioteca(), config()
    vozes = []
    if raiz:
        ligadas = set(pastas_biblioteca(raiz)) if (c["pastas"] is None and not INSTALADO) else set(c["pastas"] or [])
        antiga = _ficha_antiga(raiz) if not (raiz / "LEIA-ME.txt").exists() else None
        eu, aceitas = nome_usuario(), set(c["aceitas"])
        for p in sorted(raiz.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in AUDIO_EXT:
                continue
            pasta = p.relative_to(raiz).parts[0] if p.parent != raiz else "Sem pasta"
            if not todas_as_pastas and pasta not in ligadas:
                continue
            f = antiga(p) if antiga else ler_json(p.with_name(p.name + ".json"), {})
            vid = "lib:" + str(p.relative_to(raiz))
            nova = pasta == EQUIPE and vid not in aceitas and f.get("adicionado_por_usuario") != os.environ.get("USERNAME")
            vozes.append({
                "id": vid, "nome": f.get("nome") or p.stem, "pasta": pasta, "quem": f.get("quem", ""),
                "desc": f.get("descricao", ""), "medido": f.get("medido", ""), "genero": f.get("genero") or "?",
                "limpa": bool(f.get("estudio", True if pasta == EQUIPE else False)), "duracao": f.get("duracao") or 0,
                "nova": nova, "por": f.get("adicionado_por", "") if pasta == EQUIPE else "",
            })
    # avatares temporários: só neste PC (a foto, se tiver, fica ao lado do áudio)
    if ANEXOS.exists():
        for p in sorted(ANEXOS.iterdir()):
            if p.is_file() and p.suffix.lower() in AUDIO_EXT:
                f = ler_json(p.with_name(p.name + ".json"), {})
                vozes.append({"id": "anexo:" + p.name, "nome": p.stem, "pasta": TEMPORARIAS, "quem": p.stem,
                              "desc": f.get("descricao") or "Avatar temporário (só neste PC)", "medido": "", "genero": "?",
                              "limpa": True, "duracao": 0, "foto": bool(foto_de(p))})
    for v in vozes:
        if "foto" not in v:
            p = caminho_audio(v["id"])
            v["foto"] = bool(p and foto_de(p))
    return vozes


TEMPORARIAS = "Temporárias (só neste PC)"
FOTO_EXT = (".jpg", ".jpeg", ".png", ".webp")


def foto_de(audio):
    """foto opcional do avatar: fica ao lado do áudio, com o mesmo nome + .jpg/.png/.webp"""
    for ext in FOTO_EXT:
        f = audio.with_name(audio.name + ext)
        if f.exists():
            return f
    return None


_HG_CACHE = []


def candidatos(pool):
    """vozes que podem ser sugeridas: biblioteca + anexos + HeyGen, filtradas pelas que ele marcou"""
    vozes = [v for v in carregar_biblioteca() if not v.get("nova")] + [   # voz nova de outro editor só entra se ele escolher
        {**v, "pasta": "HeyGen", "quem": v["nome"], "desc": "", "medido": "", "limpa": True, "duracao": 0}
        for v in _HG_CACHE]
    if pool:
        marcadas = set(pool)
        vozes = [v for v in vozes if v["id"] in marcadas]
    return vozes


# ---------------------------------------------------------------- roteiro
FALA = re.compile(r"^\s*[\[\(]?([A-Za-zÀ-ÿ0-9 .'’\-_/&]{1,40}?)[\]\)]?\s*:\s+(.+)$")
CABECALHO = re.compile(r"^\s*([A-ZÀ-Ý0-9][A-ZÀ-Ý0-9 .'’\-_/&—–()]{0,60}):\s*$")
# "Woman 1:" / "Dr. Smith:" sozinho na linha (ate 4 palavras com inicial maiuscula, sem virgula):
# assim "Before you go, remember this:" continua sendo fala
CABECALHO_TITULO = re.compile(r"^\s*((?:[A-ZÀ-Ý0-9][\wÀ-ÿ.'’&()-]*\s?){1,4}(?:\s[—–-]\s[^,:]{1,40})?):\s*$")
CABECALHO_SEM_PONTOS = re.compile(r"(?i)(avatar|speaker|host|guest|locutor|apresentador|apresentadora|convidado|convidada|personagem)\s*\d{0,3}")
NAO_FALADO = re.compile(r"(?i)not spoken|n[aã]o falad|production note|nota de produ")


def _snappy(b):
    """descompacta um bloco Snappy cru (é assim que o Pages guarda o texto; sem biblioteca de fora)"""
    i, n, sh = 0, 0, 0
    while True:
        c = b[i]; i += 1; n |= (c & 0x7F) << sh; sh += 7
        if not c & 0x80:
            break
    out = bytearray()
    while i < len(b):
        tag = b[i]; i += 1; k = tag & 3
        if k == 0:
            ln = tag >> 2
            if ln >= 60:
                nb = ln - 59; ln = int.from_bytes(b[i:i + nb], "little"); i += nb
            ln += 1; out += b[i:i + ln]; i += ln
            continue
        if k == 1:
            ln = 4 + ((tag >> 2) & 7); off = ((tag >> 5) << 8) | b[i]; i += 1
        elif k == 2:
            ln = (tag >> 2) + 1; off = int.from_bytes(b[i:i + 2], "little"); i += 2
        else:
            ln = (tag >> 2) + 1; off = int.from_bytes(b[i:i + 4], "little"); i += 4
        for _ in range(ln):   # pode copiar o que acabou de escrever
            out.append(out[-off])
    return bytes(out)


def _campos(b):
    """lê os campos de uma mensagem protobuf: devolve (número, valor) com valor int ou bytes"""
    i, r = 0, []
    while i < len(b):
        v, sh = 0, 0
        while True:
            c = b[i]; i += 1; v |= (c & 0x7F) << sh; sh += 7
            if not c & 0x80:
                break
        num, tipo = v >> 3, v & 7
        if tipo == 0:
            x, sh = 0, 0
            while True:
                c = b[i]; i += 1; x |= (c & 0x7F) << sh; sh += 7
                if not c & 0x80:
                    break
            r.append((num, x))
        elif tipo == 2:
            ln, sh = 0, 0
            while True:
                c = b[i]; i += 1; ln |= (c & 0x7F) << sh; sh += 7
                if not c & 0x80:
                    break
            r.append((num, b[i:i + ln])); i += ln
        elif tipo == 1:
            i += 8
        elif tipo == 5:
            i += 4
        else:
            raise ValueError("protobuf inesperado")
    return r


def texto_do_pages(dados):
    """Pages (macOS, .pages): o texto do corpo do documento. Formato novo (Index/Document.iwa) e o antigo (index.xml)."""
    import io
    import zipfile
    try:
        z = zipfile.ZipFile(io.BytesIO(dados))
    except zipfile.BadZipFile:
        raise RuntimeError("este arquivo não parece um .pages de verdade (veio corrompido ou incompleto do Drive?)")
    nomes = z.namelist()
    if "Index/Document.iwa" in nomes:
        raw, i, bloco = z.read("Index/Document.iwa"), 0, bytearray()
        while i + 4 <= len(raw):   # cada pedaço: 0x00 + tamanho (3 bytes) + Snappy
            ln = int.from_bytes(raw[i + 1:i + 4], "little"); bloco += _snappy(raw[i + 4:i + 4 + ln]); i += 4 + ln
        bloco, j, textos = bytes(bloco), 0, []
        while j < len(bloco):   # ArchiveInfo (tamanho + mensagem) seguido do conteúdo de cada mensagem
            ln, sh = 0, 0
            while True:
                c = bloco[j]; j += 1; ln |= (c & 0x7F) << sh; sh += 7
                if not c & 0x80:
                    break
            info = _campos(bloco[j:j + ln]); j += ln
            for num, v in info:
                if num != 2:
                    continue
                mi = dict(_campos(v)); tam = mi.get(3, 0)
                if mi.get(1) == 2001:   # TSWP.StorageArchive: o texto de uma caixa (corpo, cabeçalho, nota...)
                    for n2, s in _campos(bloco[j:j + tam]):
                        if n2 == 3 and isinstance(s, bytes):
                            textos.append(s.decode("utf-8", "replace"))
                j += tam
        if not textos:
            raise RuntimeError("não achei texto neste arquivo do Pages")
        t = max(textos, key=len)   # o corpo é o maior
        return t.replace("\u2028", "\n").replace("\u2029", "\n").replace("\ufffc", "").replace("\r\n", "\n").replace("\r", "\n")
    if "index.xml" in nomes:   # Pages '09 e anteriores
        from xml.etree import ElementTree as ET
        pars = []
        for p in ET.fromstring(z.read("index.xml")).iter("{http://developer.apple.com/namespaces/sl}p"):
            pars.append("".join((e.text or "") if e.tag.endswith("}t") else ("\n" if e.tag.endswith("}br") else "") for e in p.iter() if e is not p))
        if pars:
            return "\n".join(pars)
    raise RuntimeError("não consegui ler este arquivo do Pages (abra no Pages e exporte como .docx, ou copie e cole o texto)")


def so_o_audio(dados, ext):
    """vídeo ou áudio em formato diferente -> .mp3 só com o som (até 3 minutos: é o que o clone precisa)"""
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        ent, sai = pathlib.Path(d) / ("entrada" + ext), pathlib.Path(d) / "saida.mp3"
        ent.write_bytes(dados)
        r = subprocess.run([str(FFMPEG), "-y", "-v", "error", "-i", str(ent), "-vn", "-t", "180", "-ac", "1", "-ar", "44100",
                            "-c:a", "libmp3lame", "-b:a", "192k", str(sai)], capture_output=True, creationflags=SEM_JANELA, timeout=600)
        if r.returncode or not sai.exists() or sai.stat().st_size < 1000:
            raise RuntimeError("não consegui tirar o som deste arquivo" + (" (ele não tem áudio)" if b"does not contain any stream" in r.stderr
                                                                       or b"matches no streams" in r.stderr else ""))
        return sai.read_bytes()


def texto_do_arquivo(nome, dados):
    """copy anexada -> texto. Aceita .txt, .md, .srt, .docx (Word) e .pages (Pages do macOS)."""
    ext = pathlib.Path(nome).suffix.lower()
    if ext == ".pages":
        return texto_do_pages(dados)
    if ext == ".docx":
        import io
        import zipfile
        from xml.etree import ElementTree as ET
        w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        xml = zipfile.ZipFile(io.BytesIO(dados)).read("word/document.xml")
        pars = []
        for p in ET.fromstring(xml).iter(w + "p"):
            # Shift+Enter no Word (w:br/w:cr) é quebra de linha: sem isto "JOHN:"+Shift+Enter+"Hello" virava
            # "JOHN:Hello" e a fala ia para o personagem de antes
            pedacos = []
            for el in p.iter():
                if el.tag == w + "t":
                    pedacos.append(el.text or "")
                elif el.tag in (w + "br", w + "cr"):
                    pedacos.append("\n")
                elif el.tag == w + "tab":
                    pedacos.append("\t")
            pars.append("".join(pedacos))
        return "\n".join(pars)
    if ext in (".txt", ".md", ".srt", ""):
        for cod in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                return dados.decode(cod)
            except UnicodeDecodeError:
                continue
    raise RuntimeError("formato não suportado: use .txt, .docx (Word) ou .pages (do PDF, copie e cole o texto)")


def nome_personagem(cab):
    # "MALE PRESENTER 1 — FICTIONAL ROLE" -> "MALE PRESENTER 1"
    return re.split(r"\s+[—–-]\s+", cab.strip())[0].strip().upper()


def ler_roteiro(texto):
    """Aceita 'NOME: fala' na mesma linha ou 'NOME:' sozinho numa linha com a fala embaixo.
    Cada bloco de um personagem vira UMA fala (paragrafos viram pausas). Linhas ____ e notas
    'NOT SPOKEN' sao ignoradas."""
    falas, ignorando = [], False
    linhas = [b.strip() for b in texto.splitlines()]
    contagem = {}
    for l in linhas:
        contagem[l] = contagem.get(l, 0) + 1
    # nome em maiúsculas repetido, sem dois-pontos: só vale como personagem se houver pelo menos 2 nomes assim (conversa de
    # verdade). Um slogan repetido ("BUY NOW") é fala e continua sendo lido.
    caps = {l for l, n in contagem.items() if n >= 2 and re.fullmatch(r"[A-ZÀ-Ý0-9][A-ZÀ-Ý0-9 '’\-]{1,30}", l) and re.search(r"[A-ZÀ-Ý]", l)}
    if len(caps) < 2:
        caps = set()
    for bruta in linhas:
        linha = bruta.strip()
        if not linha or re.fullmatch(r"[_\-=*~•.\s]{3,}", linha):
            continue
        # "Avatar 01" sozinho na linha, SEM dois-pontos (copy de podcast): sem isto tudo virava NARRADOR e o nome era lido em voz alta
        if CABECALHO_SEM_PONTOS.fullmatch(linha) or linha in caps:
            linha += ":"
        cab = CABECALHO.match(linha) or CABECALHO_TITULO.match(linha)
        m = None if cab else FALA.match(linha)
        if cab or (m and len(m.group(1).split()) <= 5 and m.group(1).strip().isupper()):
            nome = cab.group(1) if cab else m.group(1)
            ignorando = bool(NAO_FALADO.search(nome))
            if not ignorando:
                falas.append({"personagem": nome_personagem(nome), "texto": "" if cab else m.group(2).strip()})
            continue
        if ignorando:
            continue
        if not falas:
            falas.append({"personagem": "NARRADOR", "texto": ""})
        falas[-1]["texto"] = (falas[-1]["texto"] + "\n" + linha).strip()
    return [f for f in falas if f["texto"]]


PAPEIS = [  # palavra no nome do personagem -> palavras procuradas na biblioteca
    (r"\b(dr|dra|doctor|doutor|doutora|medic|medico|physician)\b", ["doutor", "doutora", "dr", "dra", "medic"]),
    (r"\b(nurse|enfermeir)", ["enfermeira", "nurse"]),
    (r"\b(reporter|anchor|host|presenter|narrator|narrador|apresentador|apresentadora|jornalista)\b",
     ["apresentadora", "entrevistador"]),
    (r"\b(interviewer|entrevistador)\b", ["entrevistador"]),
    (r"\b(old|velho|idoso|grandpa|vovo|avo)\b", ["velho"]),
    (r"\b(soldier|militar|army|veteran|sargento)\b", ["militar"]),
    (r"\b(texan|texano|cowboy)\b", ["texano"]),
]
FEMININO = r"\b(female|feminine|feminina|she|her|woman|women|mulher|wife|esposa|mom|mae|mother|girl|lady|dra|doutora|nurse|enfermeira|apresentadora|sra|mrs|ms|miss|filha|daughter|grandma|avo)\b"
NOMES_F = set("""sarah sara jessica jennifer emily emma olivia ava sophia mia isabella amanda ashley megan
lisa linda mary patricia susan karen nancy betty helen sandra donna carol ruth sharon michelle laura
kimberly deborah rachel rebecca anna ana maria julia juliana camila fernanda beatriz larissa gabriela
kate katie lauren hannah grace chloe nicole stephanie heather amy angela melissa brenda diane joyce
victoria jane alice claire lucy kelly tiffany samantha natalie brittany""".split())
NOMES_M = set("""john james robert michael william david richard joseph thomas charles chris christopher
daniel matthew mark paul steven steve andrew joshua kevin brian george edward ryan jason jacob gary
tim timothy jeff frank scott eric peter pedro joao carlos lucas mike tom jack bob bill joe ben sam
henry harry jake luke adam tony nick""".split())
PARAR = {"voz", "the", "dra", "dr", "mr", "mrs", "ms", "man", "woman", "old", "young", "guy", "girl"}


def chave_personagem(nome):
    """"Woman 01" = "WOMAN 1" = "woman  1": mesmo personagem"""
    n = re.sub(r"\d+", lambda m: str(int(m.group())), sem_acento(str(nome)).lower())
    return " ".join(re.findall(r"[a-z0-9]+", n))


GENERICO = re.compile(r"^(narrador|narradora|narrator|voz|voice|locutor|locutora|[a-z0-9])$")


def vozes_de_antes():
    """19/11/2026 (Murilo: "deixa pré-selecionadas as vozes que já tivermos"): personagem → voz que ele usou da última
    vez, lida dos projetos já salvos. Nome genérico (Narrador, "A") não conta: muda de voz a cada copy."""
    mem = {}
    try:
        projs = sorted(SAIDA.glob("*/projeto.json"), key=lambda p: p.stat().st_mtime)
    except OSError:
        projs = []
    for p in projs:                      # do mais antigo ao mais novo: o mais novo vale
        for nome, v in ((ler_json(p, None) or {}).get("vozes") or {}).items():
            k = chave_personagem(nome)
            if isinstance(v, dict) and v.get("id") and k and not GENERICO.match(k):
                mem[k] = {"id": v["id"], "projeto": p.parent.name}
    return mem


def sugerir_com_historico(personagens, pool, fixos=None):
    fixos = dict(fixos or {})
    existem = {v["id"] for v in candidatos(None)}
    mem, de_antes = vozes_de_antes(), {}
    base = lambda k: re.sub(r"\s*\d+$", "", k)
    numero = lambda k: int((re.search(r"(\d+)$", k) or [0, 0])[1])
    papel = {}                                 # "interviewer" → voz do MENOR número usado antes (o entrevistador principal)
    for k, m in mem.items():
        if m["id"] in existem and (base(k) not in papel or numero(k) < papel[base(k)][0]):
            papel[base(k)] = (numero(k), m)
    for p in personagens:                      # 1º nome exato ("Woman 04" = "WOMAN 04")
        m = mem.get(chave_personagem(p))
        if p not in fixos and m and m["id"] in existem and m["id"] not in fixos.values():
            fixos[p] = m["id"]
            de_antes[p] = m["projeto"]
    pelo_nome = set(fixos.values())            # voz de outro personagem desta copy: "Woman 05" não herda a da Woman 01
    for p in personagens:                      # 2º mesmo papel com outro número ("Interviewer 03" → o entrevistador de antes)
        m = (papel.get(base(chave_personagem(p))) or (0, None))[1]
        if p not in fixos and m and m["id"] not in pelo_nome and not GENERICO.match(base(chave_personagem(p))):
            fixos[p] = m["id"]
            de_antes[p] = m["projeto"]
    saida = sugerir(personagens, candidatos(pool), fixos)
    for p, proj in de_antes.items():
        saida[p]["motivo"] = f"a mesma voz que você usou em \"{proj}\""
    return saida


def sugerir(personagens, vozes, fixos=None):
    """fixos = {personagem: id} que ele ja escolheu na mao (nao mexe e nao repete essas vozes)"""
    fixos = fixos or {}
    usadas, saida = set(fixos.values()), {}
    for nome in personagens:
        if nome in fixos:
            saida[nome] = {"id": fixos[nome], "motivo": "escolhida por você"}
            continue
        n = sem_acento(nome)
        tokens = re.findall(r"[a-z0-9]+", n)
        palavras = [w for w in tokens if len(w) >= 2 and w not in PARAR]
        # so primeiro nome comum (JOHN, SARAH) nao e famoso: evita cair no "Daymond John"
        so_primeiro_nome = len(palavras) == 1 and palavras[0] in NOMES_F | NOMES_M
        escolha, motivo = None, ""
        # 1) nome de famoso/pessoa igual ao da biblioteca
        cand = []
        for v in vozes:
            if v["pasta"] == "Famosos" and so_primeiro_nome:
                continue
            alvo = sem_acento(v["quem"] + " " + v["nome"])
            pontos = sum(1 for w in palavras if re.search(r"\b" + re.escape(w) + r"\b", alvo))
            if pontos:
                cand.append((pontos, v["pasta"] == "Famosos", v["limpa"], v["duracao"], v))
        cand.sort(key=lambda c: c[:4], reverse=True)
        for c in cand:
            if c[4]["id"] not in usadas:
                escolha, motivo = c[4], f"nome bate com \"{c[4]['quem'] or c[4]['nome']}\""
                break
        genero = "f" if re.search(FEMININO, n) or any(t in NOMES_F for t in tokens) else "m"
        # 2) papel (doutor, enfermeira, velho...)
        if not escolha:
            for padrao, chaves in PAPEIS:
                if re.search(padrao, n):
                    for v in vozes:
                        alvo = sem_acento(v["quem"] + " " + v["nome"])
                        if v["id"] not in usadas and v["pasta"] not in ("Famosos", "HeyGen") and any(k in alvo for k in chaves) \
                                and v["genero"] in (genero, "?"):
                            escolha, motivo = v, f"papel parecido: \"{v['quem'] or v['nome']}\""
                            break
                if escolha:
                    break
        # 3) voz generica do mesmo genero, som limpo, sem ser famoso
        if not escolha:
            # voz de pessoa real (Famosos) ou do HeyGen so entra se o nome bater (passo 1)
            pool = [v for v in vozes if v["id"] not in usadas and v["pasta"] in ("Sem identificação", "Outros", "Sem pasta", EQUIPE)
                    and v["genero"] == genero]
            # papel generico: primeiro as vozes sem identificacao (personagens com nome ficam para quando o nome bater)
            pool.sort(key=lambda v: (v["limpa"], v["pasta"] == "Sem identificação", v["duracao"]), reverse=True)
            if pool:
                escolha = pool[0]
                motivo = f"voz {'feminina' if genero == 'f' else 'masculina'} de som limpo (sem nome parecido)"
        if escolha:
            usadas.add(escolha["id"])
        saida[nome] = {"id": escolha["id"] if escolha else "", "motivo": motivo}
    return saida



# ---------------------------------------------------------------- motor: HeyGen ou ElevenLabs direto
# 15/11/2026 (Murilo: "quero ter tanto o HeyGen quanto o ElevenLabs como opção", chave de contas + modelo junto do botão
# Gerar = prévia 2). Contas do ElevenLabs = as chaves da aba Conexões do Duck Manager (elevenlabs.dat, uma por linha, lidas
# pelo assets\eleven.py; o app nunca mostra nem grava a chave, só uma impressão dela). Cada conta do ElevenLabs tem os SEUS
# clones (clones_elevenlabs.json); o HeyGen continua com o clones_heygen.json.
ELEVEN_API = "https://api.elevenlabs.io/v1"
CLONES_ELEVEN = DADOS / "clones_elevenlabs.json"   # {impressão da chave: {voz da biblioteca: voice_id}}
# 16/11/2026: desde ~09/11 a fala do HeyGen (create_speech_without_player) só aceita os modelos próprios dele
# (heygen-voice-1/turbo) e devolve WAV; o pedido "engine elevenlabs / eleven_v4" era ignorado. ElevenLabs no HeyGen só
# existe para VÍDEO. Prova: os áudios do HeyGen viraram WAV a partir de 09/11. ElevenLabs v4 de verdade = conta ElevenLabs.
# O id "padrao" fica (é o que está gravado no config de todo mundo e na assinatura das falas já prontas).
MODELOS_HEYGEN = [
    {"id": "padrao", "nome": "HeyGen Voice (não é ElevenLabs)",
     "desc": "modelo próprio do HeyGen. Desde 09/11/2026 o HeyGen não gera mais áudio com o ElevenLabs: "
             "para o som do ElevenLabs v4, escolha uma conta ElevenLabs"},
    {"id": "heygen-voice-1-turbo", "nome": "HeyGen Voice Turbo", "desc": "mais rápido, mesmo modelo do HeyGen"},
]
_MODELO_HEYGEN_ANTIGO = {"heygen-voice-1": "padrao"}   # opção que existiu só na 1.0.5/1.0.6: é o mesmo que o padrão
MODELO_ELEVEN_PADRAO = "eleven_v4"   # o que eles escolheram (existe na lista da ElevenLabs desde 11/2026)
_ELEVEN_INFO = {"t": 0.0, "contas": None, "modelos": None}


def chaves_eleven():
    try:
        import eleven   # assets do Duck (mesma pasta do heygen.py)
        return eleven.chaves()
    except Exception:  # noqa: BLE001 — sem conexão do ElevenLabs no Manager: só o HeyGen aparece
        return []


def impressao(k):
    return hashlib.sha1(k.encode()).hexdigest()[:10]


def motor():
    """a conta e o modelo escolhidos (config.json). Conta do ElevenLabs que sumiu do Manager: volta para o HeyGen."""
    c = config()
    conta, modelo = c.get("motor_conta") or "", c.get("motor_modelo") or ""
    if not conta:
        # 17/12/2026 (Alice): quem nunca escolheu conta e NÃO tem HeyGen conectado começava num HeyGen morto (botão
        # travado) com o ElevenLabs ali do lado. Sem escolha salva: HeyGen se estiver conectado, senão a 1ª ElevenLabs.
        ks = [] if chave() else chaves_eleven()
        conta = "eleven:" + impressao(ks[0]) if ks else "heygen"
    if conta.startswith("eleven:"):
        k = next((x for x in chaves_eleven() if impressao(x) == conta[7:]), None)
        if k:
            return {"tipo": "eleven", "conta": conta, "chave": k, "modelo": modelo or MODELO_ELEVEN_PADRAO}
    modelo = _MODELO_HEYGEN_ANTIGO.get(modelo, modelo)
    return {"tipo": "heygen", "conta": "heygen", "chave": None,
            "modelo": modelo if modelo in [m["id"] for m in MODELOS_HEYGEN] else "padrao"}


def etiqueta_motor(m=None):
    """vai na assinatura das falas: mudar de modelo gera de novo; o "padrão" do HeyGen mantém a etiqueta antiga"""
    m = m or motor()
    if m["tipo"] == "heygen":
        return "eleven_v4" if m["modelo"] == "padrao" else m["modelo"]
    return "el:" + m["modelo"]


def _eleven(metodo, caminho, chave, **kw):
    r = requests.request(metodo, ELEVEN_API + caminho, headers={"xi-api-key": chave, **kw.pop("headers", {})},
                         timeout=kw.pop("timeout", 120), **kw)
    if not r.ok:
        try:
            det = r.json().get("detail", {})
            det = det.get("message", det) if isinstance(det, dict) else det
        except ValueError:
            det = r.text[:200]
        if re.search(r"verif", str(det), re.I):   # visto em 15/11/2026 com a voz da Kylie Jenner
            raise RuntimeError("o ElevenLabs bloqueou esta voz: ele pede verificação de quem é o dono da voz (acontece com "
                               "voz de pessoa famosa). Gere esta voz pelo HeyGen ou use outra voz da biblioteca")
        if re.search(r"payment|invoice", str(det), re.I):   # visto em 22/11/2026 na ElevenLabs 2 (a chave estava boa)
            raise RuntimeError("a assinatura desta conta do ElevenLabs está com o pagamento pendente ou recusado: "
                               "pague a última fatura no site do ElevenLabs (Assinatura) ou escolha outra conta. "
                               f"Nada foi cobrado. ({det})")
        if r.status_code == 402 or re.search(r"quota|credit", str(det), re.I):
            raise RuntimeError(f"a conta do ElevenLabs está sem crédito ({det})")
        if r.status_code == 401:
            raise RuntimeError(f"a chave desta conta do ElevenLabs não vale mais: confira no Duck Manager › Conexões ({det})")
        raise RuntimeError(f"o ElevenLabs recusou ({r.status_code}: {det})")
    return r


def info_contas(forcar=False):
    """contas + créditos (guardado 60 s: abrir a tela não pode esperar a internet toda vez)"""
    if not forcar and _ELEVEN_INFO["contas"] is not None and time.time() - _ELEVEN_INFO["t"] < 60:
        return _ELEVEN_INFO["contas"], _ELEVEN_INFO["modelos"]
    contas = [{"id": "heygen", "tipo": "heygen", "nome": "HeyGen", "creditos": None, "unidade": "créditos",
               "conectada": chave()}]
    if chave():
        try:
            contas[0]["creditos"] = HG.creditos(hg().usuario())
        except Exception as e:  # noqa: BLE001
            contas[0]["erro"] = str(e)[:120]
    modelos = None
    for i, k in enumerate(chaves_eleven()):
        c = {"id": "eleven:" + impressao(k), "tipo": "eleven", "nome": f"ElevenLabs {i + 1}", "creditos": None,
             "unidade": "caracteres", "conectada": True}
        try:
            s = _eleven("GET", "/user/subscription", k, timeout=20).json()
            c["creditos"] = max(0, int(s.get("character_limit") or 0) - int(s.get("character_count") or 0))
            c["plano"] = s.get("tier") or ""
            if str(s.get("status") or "") in ("past_due", "unpaid", "incomplete", "incomplete_expired", "canceled"):
                # 22/11/2026: a ElevenLabs 2 mostrava 309 mil caracteres mas recusava tudo (fatura atrasada)
                c["erro"] = "pagamento pendente: pague a fatura no site do ElevenLabs para voltar a gerar"
                c["pendente"] = True
                c["creditos"] = 0
        except Exception as e:  # noqa: BLE001
            c["erro"] = str(e)[:120]
        if modelos is None:
            try:
                modelos = [{"id": x["model_id"], "nome": x.get("name") or x["model_id"],
                            "desc": (x.get("description") or "")[:90]}
                           for x in _eleven("GET", "/models", k, timeout=20).json() if x.get("can_do_text_to_speech")]
            except Exception:  # noqa: BLE001
                modelos = None
        contas.append(c)
    if modelos is None:
        modelos = [{"id": "eleven_v4", "nome": "Eleven v4", "desc": ""}, {"id": "eleven_v3", "nome": "Eleven v3", "desc": ""},
                   {"id": "eleven_multilingual_v2", "nome": "Eleven Multilingual v2", "desc": ""}]
    _ELEVEN_INFO.update(t=time.time(), contas=contas, modelos=modelos)
    return contas, modelos


def clonar_eleven(id_voz, nome, log, m):
    if id_voz.startswith("hg:"):
        raise RuntimeError(f"a voz \"{nome}\" é do HeyGen e não existe no ElevenLabs: escolha uma voz da biblioteca "
                           "ou gere esta fala pelo HeyGen")
    fp = m["conta"][7:]
    todas = ler_json(CLONES_ELEVEN, {})
    clones = todas.setdefault(fp, {})
    if id_voz in clones:
        if clones[id_voz] in _VOZ_OK:
            return clones[id_voz]
        try:
            _eleven("GET", f"/voices/{clones[id_voz]}", m["chave"], timeout=20)
            _VOZ_OK.add(clones[id_voz])
            return clones[id_voz]
        except RuntimeError as e:
            if not re.search(r"404|not.?found|does not exist", str(e), re.I):
                return clones[id_voz]   # outro erro (internet): tenta usar assim mesmo
            log(f"A voz \"{nome}\" não existe mais nesta conta do ElevenLabs: clonando de novo...")
    origem = caminho_audio(id_voz)
    if not origem or not origem.exists():
        raise RuntimeError(f"o arquivo da voz não existe mais ({origem})")
    corte = DADOS / "tmp_clone_eleven.mp3"
    subprocess.run(creationflags=SEM_JANELA, args=[str(FFMPEG), "-y", "-v", "error", "-i", str(origem), "-t", "180", "-vn",
                                                   "-map_metadata", "-1", "-ac", "1", "-ar", "44100", "-c:a", "libmp3lame",
                                                   "-b:a", "128k", str(corte)], check=True)
    log(f"Clonando a voz \"{nome}\" no ElevenLabs...")
    try:
        with open(corte, "rb") as f:
            r = _eleven("POST", "/voices/add", m["chave"], timeout=300,
                        data={"name": ("D1 " + nome)[:64], "remove_background_noise": "true"},
                        files=[("files", ("voz.mp3", f, "audio/mpeg"))])
    finally:
        corte.unlink(missing_ok=True)
    vid = r.json().get("voice_id")
    if not vid:
        raise RuntimeError(f"o ElevenLabs não devolveu o id da voz: {r.text[:200]}")
    clones[id_voz] = vid
    CLONES_ELEVEN.write_text(json.dumps(todas, indent=1, ensure_ascii=False), encoding="utf-8")
    _VOZ_OK.add(vid)
    return vid


# Emoções/tags de voz entre colchetes ("[whispers] I can't believe it"), 21/11/2026 (Murilo: "pesquisa emoção Eleven
# Labs"). Ficam DENTRO do texto da fala. Quem entende: ElevenLabs v3/v4/v4 Turbo e HeyGen Voice (vozes instantâneas,
# que é o que o app clona). Modelos antigos do ElevenLabs (Multilingual v2, Flash, Turbo v2) LERIAM a tag em voz alta:
# para eles a tag sai do texto antes de pedir.
TAG_RE = re.compile(r"\[[^\[\]\n]{1,80}\]")


def sem_tags(t):
    return re.sub(r"\s{2,}", " ", TAG_RE.sub(" ", t or "")).strip()


def modelo_entende_tags(m=None):
    m = m or motor()
    return m["tipo"] == "heygen" or bool(re.search(r"_v3|_v4", m["modelo"]))


def tag_ativa(frases, k):
    """a última emoção [x] que vem ANTES da frase k (ela continua valendo até a próxima). Regravar só a frase k precisa
    levá-la junto, senão o pedaço novo sai com outro tom (achado na revisão de 23/11/2026)."""
    for fr in reversed(frases[:k]):
        ms = TAG_RE.findall(fr)
        if ms:
            return ms[-1] + " "
    return ""


def com_tag_ativa(frases, k, texto):
    return texto if TAG_RE.match(texto.lstrip()) else tag_ativa(frases, k) + texto


_ELEVEN_SO_128 = set()   # contas (impressão da chave) cujo plano recusa o 192k


def falar(texto, voice_id, destino, forcar=False):
    """UMA fala paga -> destino (.mp3 de verdade). Devolve o nome do motor que fez (vai para o registro)."""
    m = motor()
    if not modelo_entende_tags(m) and TAG_RE.search(texto):
        texto = sem_tags(texto)
    if not texto.strip():   # sobrou só a emoção (modelo que não entende tags): um respiro curto em vez de erro
        subprocess.run(creationflags=SEM_JANELA, check=True, args=[str(FFMPEG), "-y", "-v", "error", "-f", "lavfi", "-i",
                       "anullsrc=r=44100:cl=mono", "-t", "0.3", "-c:a", "libmp3lame", "-b:a", "128k", str(destino)])
        return "silêncio"
    if m["tipo"] == "eleven":
        # 30/11/2026: a ElevenLabs 1 virou plano "payg" e recusa o 192k ("only available on the Creator tier"):
        # nessa conta cai para 128k (a mesma qualidade do site) e lembra, para não perder um pedido em cada fala
        fmt = "mp3_44100_128" if impressao(m["chave"]) in _ELEVEN_SO_128 else "mp3_44100_192"
        try:
            r = _eleven("POST", f"/text-to-speech/{voice_id}?output_format={fmt}", m["chave"], timeout=300,
                        json={"text": texto, "model_id": m["modelo"]})
        except RuntimeError as e:
            if fmt.endswith("192") and re.search(r"output.format|tier", str(e), re.I):
                _ELEVEN_SO_128.add(impressao(m["chave"]))
                TRABALHO.setdefault("log", []).append(time.strftime("%H:%M:%S ") + "esta conta do ElevenLabs não libera a qualidade 192k: usando 128k")
                r = _eleven("POST", f"/text-to-speech/{voice_id}?output_format=mp3_44100_128", m["chave"], timeout=300,
                            json={"text": texto, "model_id": m["modelo"]})
            else:
                raise
        if not r.content:
            raise RuntimeError("o ElevenLabs devolveu um áudio vazio")
        tmp = pathlib.Path(destino).with_suffix(".part")
        tmp.write_bytes(r.content)
        tmp.replace(destino)
        garantir_mp3(destino)
        return "ElevenLabs " + m["modelo"]
    args = {"text": texto, "voiceId": voice_id}
    if m["modelo"] != "padrao":   # "padrao" = o HeyGen escolhe (heygen-voice-1). O antigo pedido de ElevenLabs v4 era ignorado
        args["model"] = m["modelo"]
    if forcar:
        args["forceRegenerate"] = True   # sem ele o HeyGen devolve do cache o MESMO áudio (variações iguais)
    d = hg().m.call("create_speech_without_player", args, tentativas=1)
    url = d.get("audio_url") or d.get("url")
    if not url:
        raise RuntimeError(f"o HeyGen não devolveu o áudio: {str(d)[:200]}")
    baixar(url, destino)
    return "HeyGen " + str(d.get("engine") or d.get("model") or m["modelo"])


def chave_lib(texto, id_voz):
    """texto + voz da BIBLIOTECA (não do motor): trocar de conta/modelo não regera o que já estava pronto"""
    return hashlib.sha1(json.dumps([texto.strip(), id_voz or ""]).encode()).hexdigest()[:12]


def tem_audio(p):
    """arquivo de áudio que existe E tem conteúdo (uma junção que falhou deixava um .mp3 de 0 bytes, visto em 15/11/2026)"""
    try:
        return p.is_file() and p.stat().st_size > 1000
    except OSError:
        return False


def prontas_do_projeto(pasta):
    """{chave_lib: arquivo} das falas do projeto que já têm áudio"""
    pj = ler_json(pasta / "projeto.json", {})
    out = {}
    for x in pj.get("falas", []):
        if x.get("arquivo") and x.get("voz") and (x.get("texto") or "").strip() and tem_audio(pasta / x["arquivo"]):
            out.setdefault(chave_lib(x["texto"], x["voz"]), x["arquivo"])
    return out


# ---------------------------------------------------------------- HeyGen
_HG = None


def hg():
    global _HG
    if os.environ.get("DUCK_SEM_REDE"):    # só em teste: nenhum teste meu pode falar com o HeyGen (renovar o login derruba o do Murilo)
        raise RuntimeError("sem rede (teste)")
    if _HG is None:
        _HG = HG.HeyGen()
    return _HG


# 03/11/2026 (Murilo: "antes de gerar, o próprio montador pode avisar: libere espaço para novas vozes serem clonadas"):
# o plano do HeyGen tem um limite de vozes clonadas (70). Clonar uma voz nova da biblioteca com a conta cheia dá erro e
# derruba as falas daquele personagem. Por isso o custo (/api/custo_gerar) também diz quantas vozes NOVAS vão ser clonadas
# e quantas vagas a conta tem; a tela avisa antes de gerar.
_VAGAS = {"t": 0.0, "n": None}


def clones_no_heygen():
    """quantas vozes privadas a conta já tem (guardado 2 min); None se não deu para saber (sem internet, login vencido)"""
    if _VAGAS["n"] is not None and time.time() - _VAGAS["t"] < 120:
        return _VAGAS["n"]
    if os.environ.get("DUCK_TESTE_CLONES"):
        return int(os.environ["DUCK_TESTE_CLONES"])
    try:
        n = len(hg().vozes("private", paginas=30))
    except Exception as e:  # noqa: BLE001
        print("vagas do HeyGen:", e, flush=True)
        return None
    _VAGAS.update(t=time.time(), n=n)
    return n


def vozes_heygen():
    itens = hg().vozes("private", paginas=30)
    feitos_pelo_app = {str(v).replace("pendente:", "") for v in ler_json(CLONES, {}).values()}  # ja aparecem na biblioteca: nao repetir
    _HG_CACHE[:] = [{"id": "hg:" + v["voice_id"], "nome": (v.get("name") or "").strip(),
                     "genero": (v.get("gender") or "?")[:1], "previa": v.get("preview_audio_url") or ""} for v in itens
                    if v.get("voice_id") and v["voice_id"] not in feitos_pelo_app]
    return _HG_CACHE


def vozes_heygen_rapido():
    """a lista do HeyGen leva uns 6 s para chegar: responde na hora com a guardada e atualiza por trás (vale na próxima abertura)"""
    arq = DADOS / "vozes_heygen.json"
    guardada = ler_json(arq, None)

    def atualizar():
        try:
            novas = vozes_heygen()
            arq.write_text(json.dumps(novas, ensure_ascii=False), encoding="utf-8")
        except Exception as e:
            print("vozes do HeyGen:", e, flush=True)
    if guardada is not None:
        _HG_CACHE[:] = guardada
        threading.Thread(target=atualizar, daemon=True).start()
        return guardada
    atualizar()
    return list(_HG_CACHE)


def caminho_audio(id_voz):
    """id da tela -> arquivo, sempre DENTRO da pasta certa (um id com ..\\ não lê outros arquivos do PC)"""
    for pre, base in (("lib:", biblioteca()), ("anexo:", ANEXOS), ("saida:", SAIDA)):
        if id_voz.startswith(pre) and base:
            p = (base / id_voz[len(pre):]).resolve()
            return p if base.resolve() in p.parents and p.suffix.lower() in AUDIO_EXT else None   # só áudio
    return None


def linha_concat(p):
    """linha da lista do ffmpeg concat; apóstrofo no caminho ("Doug's VSL", "O'BRIEN") quebrava a lista"""
    return "file '" + pathlib.Path(p).as_posix().replace("'", "'\\''") + "'"


_VOZ_OK = set()   # clones já conferidos nesta sessão


def voz_ainda_existe(voice_id):
    """False só quando o HeyGen diz que a voz não existe (ou falhou); erro de rede/outro = True (não apaga nada por engano)"""
    if voice_id in _VOZ_OK:
        return True
    try:
        s = hg().m.call("get_voice", {"voiceId": voice_id}, tentativas=1)
    except Exception as e:  # noqa: BLE001
        if re.search(r"not\s*found|404|does not exist|n[aã]o (existe|encontrad)", str(e), re.I):
            return False
        return True
    s = s.get("data", s) if isinstance(s, dict) else {}
    if str(s.get("status") or s.get("clone_status") or "").lower() in ("failed", "error", "deleted"):
        return False
    if not (s.get("voice_id") or s.get("id")) and re.search(r"not\s*found|does not exist", json.dumps(s), re.I):
        return False          # resposta de erro que veio como dado, sem exceção
    _VOZ_OK.add(voice_id)
    return True


def clone_voice_compat(asset, nome_voz):
    """09/11/2026: o HeyGen passou a recusar o formato antigo ("name: Field required; audio: Input should be a valid list").
    Tenta o antigo e, se for recusado POR FORMATO (recusa não cria clone nem gasta), os formatos novos. Outro erro sobe na hora."""
    aud = {"type": "asset_id", "asset_id": asset}
    formatos = [
        {"audio": aud, "voiceName": nome_voz, "removeBackgroundNoise": True},
        {"audio": [aud], "name": nome_voz, "removeBackgroundNoise": True},
        {"audio": [aud], "name": nome_voz, "voiceName": nome_voz, "removeBackgroundNoise": True},
        {"audio": [asset], "name": nome_voz, "removeBackgroundNoise": True},
    ]
    ultimo = None
    for args in formatos:
        try:
            return hg().m.call("clone_voice", args, tentativas=1)
        except Exception as e:  # noqa: BLE001
            if not re.search(r"validation error|field required|valid list|valid dict|extra (inputs|fields)", str(e), re.I):
                raise
            ultimo = e
    raise ultimo


def clonar(id_voz, nome, log):
    """Clona no HeyGen (uma vez so; fica guardado em clones_heygen.json) ou na conta do ElevenLabs escolhida."""
    m = motor()
    if m["tipo"] == "eleven":
        return clonar_eleven(id_voz, nome, log, m)
    if id_voz.startswith("hg:"):
        return id_voz[3:]
    clones = ler_json(CLONES, {})
    pendente = None
    if id_voz in clones:
        if not str(clones[id_voz]).startswith("pendente:"):
            # 09/11/2026: o clone pode ter sumido da conta (apagado, conta trocada) → "Voice not found" no Gerar.
            # Confere 1x por sessão (get_voice não gasta); sumiu = esquece o código e clona de novo do áudio da biblioteca.
            if voz_ainda_existe(clones[id_voz]):
                return clones[id_voz]
            log(f"A voz \"{nome}\" não existe mais no HeyGen: clonando de novo a partir do áudio da biblioteca...")
            clones.pop(id_voz, None)
            CLONES.write_text(json.dumps(clones, indent=1, ensure_ascii=False), encoding="utf-8")
        else:
            pendente = clones[id_voz][9:]   # o HeyGen já aceitou o clone numa vez anterior: só espera ficar pronto
    origem = caminho_audio(id_voz)
    if pendente:
        log(f"Esperando o clone da voz \"{nome}\" (pedido antes) ficar pronto...")
        return esperar_clone(id_voz, pendente, clones)
    if not origem or not origem.exists():
        raise RuntimeError(f"o arquivo da voz não existe mais ({origem})")
    corte = DADOS / "tmp_clone.mp3"
    # o HeyGen so usa os 3 primeiros minutos; cortar deixa o envio leve
    # 44.1 kHz obrigatorio: mp3 a 48 kHz e recusado pelo HeyGen ("Stored file type not supported", visto em 24/10)
    subprocess.run(creationflags=SEM_JANELA, args=[str(FFMPEG), "-y", "-v", "error", "-i", str(origem), "-t", "180", "-vn", "-map_metadata", "-1",
                    "-ac", "1", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "128k", str(corte)], check=True)
    log(f"Enviando a voz \"{nome}\" para o HeyGen...")
    asset = hg().subir(str(corte), "audio/mpeg")
    corte.unlink(missing_ok=True)
    log(f"Clonando a voz \"{nome}\" no HeyGen...")
    d = clone_voice_compat(asset, ("D1 " + nome)[:64])
    clone_id = d.get("voice_clone_id") or d.get("voice_id") or d.get("id")
    if not clone_id:
        raise RuntimeError(f"o HeyGen nao devolveu o id do clone: {d}")
    # guarda JÁ (antes de ficar pronto): se a internet cair na espera, a próxima vez continua daqui em vez de
    # criar outra "D1 <nome>" duplicada na conta
    clones[id_voz] = "pendente:" + clone_id
    CLONES.write_text(json.dumps(clones, indent=1, ensure_ascii=False), encoding="utf-8")
    return esperar_clone(id_voz, clone_id, clones)


def esperar_clone(id_voz, clone_id, clones):
    for _ in range(90):
        s = hg().m.call("get_voice", {"voiceId": clone_id})
        s = s.get("data", s) if isinstance(s, dict) else {}
        status = str(s.get("status") or s.get("clone_status") or "").lower()
        if status in ("complete", "completed", "active", "ready"):
            voice_id = s.get("voice_id") or s.get("id") or clone_id
            clones[id_voz] = voice_id
            CLONES.write_text(json.dumps(clones, indent=1, ensure_ascii=False), encoding="utf-8")
            _VAGAS["n"] = None               # a conta ganhou uma voz: o número de vagas guardado deixou de valer
            return voice_id
        if status in ("failed", "error"):
            clones.pop(id_voz, None)   # falhou de vez: a próxima vez clona do zero
            CLONES.write_text(json.dumps(clones, indent=1, ensure_ascii=False), encoding="utf-8")
            raise RuntimeError(f"clone falhou: {s}")
        time.sleep(3)
    raise RuntimeError("clone demorou demais")


# Tamanho maximo de cada pedido. O HeyGen aceita ate 5000 caracteres, mas o ElevenLabs v4 perde qualidade/corta
# em blocos longos (visto pelo Murilo): 2500 por seguranca. Bloco maior e dividido e os pedacos sao juntados.
LIMITE = next((int(a.split("=")[1]) for a in sys.argv if a.startswith("--limite=")), 2500)


def dividir(texto, limite=None):
    """corta em paragrafos; paragrafo grande demais e cortado no fim de uma frase (nunca no meio)"""
    limite = limite or LIMITE
    pedacos = []
    for par in texto.split("\n"):
        if len(par) <= limite:
            pedacos.append(par)
            continue
        frases = []
        for fr in re.split(r"(?<=[.!?…])\s+", par):
            # frase sozinha maior que o limite (sem ponto): corta na virgula, e em ultimo caso no espaco
            while len(fr) > limite:
                corte = max(fr.rfind(", ", 0, limite), fr.rfind("; ", 0, limite))
                corte = corte + 1 if corte > limite // 3 else (fr.rfind(" ", 0, limite) if fr.rfind(" ", 0, limite) > 0 else limite)
                frases.append(fr[:corte].strip())
                fr = fr[corte:].strip()
            frases.append(fr)
        atual = ""
        for fr in frases:
            if atual and len(atual) + len(fr) + 1 > limite:
                pedacos.append(atual)
                atual = fr
            else:
                atual = (atual + " " + fr).strip()
        if atual:
            pedacos.append(atual)
    partes, atual = [], ""
    for p in pedacos:
        if atual and len(atual) + len(p) + 1 > limite:
            partes.append(atual)
            atual = p
        else:
            atual = (atual + "\n" + p).strip()
    return partes + ([atual] if atual else [])


def juntar(pedacos, destino):
    for p in pedacos:
        garantir_mp3(p)
    if len(pedacos) == 1:
        pedacos[0].replace(destino)
        return
    lista = destino.with_suffix(".txt")
    lista.write_text("".join(linha_concat(p) + "\n" for p in pedacos), encoding="utf-8")
    subprocess.run(creationflags=SEM_JANELA, args=[str(FFMPEG), "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lista), "-c", "copy",
                    str(destino)], check=True)
    lista.unlink()
    for p in pedacos:
        p.unlink()


def e_mp3(p):
    """o arquivo é MP3 de verdade? (o nome não basta: o HeyGen passou a mandar WAV, 15/11/2026)"""
    try:
        with open(p, "rb") as f:
            c = f.read(3)
    except OSError:
        return False
    return c[:3] == b"ID3" or (len(c) >= 2 and c[0] == 0xFF and (c[1] & 0xE0) == 0xE0)


def garantir_mp3(p):
    """arquivo .mp3 que na verdade é WAV (ou outro formato): converte no lugar. Sem isto juntar partes falhava
    ("Exactly one MP3 audio stream is required") e o áudio já pago ficava solto em _parte_*.mp3"""
    p = pathlib.Path(p)
    if p.suffix.lower() != ".mp3" or not p.exists() or e_mp3(p):
        return
    tmp = p.with_name(p.stem + ".conv.mp3")
    subprocess.run(creationflags=SEM_JANELA, args=[str(FFMPEG), "-y", "-v", "error", "-i", str(p), "-c:a", "libmp3lame",
                                                   "-b:a", "192k", str(tmp)], check=True)
    tmp.replace(p)


def baixar(url, destino):
    """o audio ja foi pago: insiste no download (internet oscilando) antes de desistir"""
    ultimo = None
    for k in range(4):
        try:
            r = requests.get(url, timeout=120)
            r.raise_for_status()
            if not r.content:
                raise RuntimeError("arquivo vazio")
            tmp = destino.with_suffix(".part")
            tmp.write_bytes(r.content)
            tmp.replace(destino)
            garantir_mp3(destino)
            return
        except Exception as e:
            ultimo = e
            time.sleep(3 * (k + 1))
    raise RuntimeError(f"o áudio foi gerado mas não consegui baixar ({ultimo}). Link: {url}")


FFPROBE = FFMPEG.with_name("ffprobe.exe") if FFMPEG else None
INTERVALO = 0     # segundos entre uma fala e a próxima na montagem (pedido dele: colado, sem espaço)


def duracao(p):
    if not FFPROBE:   # sem ffmpeg no PC: a tela avisa; aqui só não quebra a lista de projetos
        return 0.0
    r = subprocess.run(creationflags=SEM_JANELA, args=[str(FFPROBE), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                       capture_output=True, text=True)
    return float(r.stdout.strip() or 0)


def montar(pasta, falas, log=print):
    """Depois de gerar: 'roteiro completo.mp3' (tudo em ordem) e '<projeto>.xml' para o Premiere, no mesmo
    padrão dos XML da Tradução Gih: todas as falas numa faixa só, em sequência (INTERVALO entre elas, hoje 0 = coladas), cada
    personagem com uma cor (label) do Premiere, um marcador por fala."""
    from urllib.parse import quote
    from xml.sax.saxutils import escape
    itens = []
    for n, f in enumerate(falas, 1):
        p = pasta / nome_arquivo(n, f["personagem"])
        if p.exists():
            itens.append((n, f["personagem"], p, duracao(p)))
    if not itens:
        return None
    faltam = len(falas) - len(itens)
    # 1) audio completo
    silencio = pasta / "_silencio.mp3"
    if INTERVALO > 0:
        subprocess.run(creationflags=SEM_JANELA, args=[str(FFMPEG), "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", str(INTERVALO),
                        "-c:a", "libmp3lame", "-b:a", "128k", str(silencio)], check=True)
    lista = pasta / "_lista.txt"
    linhas = []
    for i, (_, _, p, _) in enumerate(itens):
        if i and INTERVALO > 0:
            linhas.append(linha_concat(silencio))
        linhas.append(linha_concat(p))
    lista.write_text("\n".join(linhas), encoding="utf-8")
    completo = pasta / "roteiro completo.mp3"
    # recodifica (nao "copy"): falas com taxas diferentes juntam sem estalo e a duracao fica certa no Premiere
    subprocess.run(creationflags=SEM_JANELA, args=[str(FFMPEG), "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lista), "-ac", "1",
                    "-ar", "48000", "-c:a", "libmp3lame", "-b:a", "192k", str(completo)], check=True)
    lista.unlink()
    silencio.unlink(missing_ok=True)
    # 2) XML do Premiere
    tb = 30
    rate = f"<rate><timebase>{tb}</timebase><ntsc>FALSE</ntsc></rate>"
    url = lambda p: "file://localhost/" + quote(p.resolve().as_posix(), safe="/:")
    pers = list(dict.fromkeys(x[1] for x in itens))
    # todas as falas numa faixa só, uma atrás da outra; cada personagem com uma cor (label) do Premiere
    cor = {p: CORES_PREMIERE[i % len(CORES_PREMIERE)] for i, p in enumerate(pers)}
    lbl = lambda p: f"<labels><label2>{cor[p]}</label2></labels>"
    faixa = []
    mestres, marcadores, t, quadro = [], [], 0.0, 0
    for n, personagem, p, d in itens:
        # conta em quadros (não em segundos arredondados): colado sem espaço, um arredondamento deixaria um clipe
        # 1 quadro por cima do outro ou um buraco de 1 quadro; int() nunca passa do fim do áudio
        fid, da = f"f{n:03d}", max(1, int(d * tb))
        ini = quadro
        quadro += da + round(INTERVALO * tb)
        nome = p.stem
        arq = (f'<file id="{fid}"><name>{escape(p.name)}</name><pathurl>{url(p)}</pathurl>{rate}<duration>{da}</duration>'
               f"<media><audio><samplecharacteristics><depth>16</depth><samplerate>44100</samplerate>"
               f"</samplecharacteristics><channelcount>1</channelcount></audio></media></file>")
        mestres.append(f'<clip id="m{fid}"><masterclipid>m{fid}</masterclipid><ismasterclip>TRUE</ismasterclip>'
                       f"<name>{escape(nome)}</name><duration>{da}</duration>{rate}<media><audio><track>"
                       f'<clipitem id="mc{fid}"><masterclipid>m{fid}</masterclipid><name>{escape(nome)}</name>{rate}'
                       f"<duration>{da}</duration><in>0</in><out>{da}</out>{arq}<sourcetrack><mediatype>audio"
                       f"</mediatype><trackindex>1</trackindex></sourcetrack></clipitem></track></audio></media>"
                       f"{lbl(personagem)}</clip>")
        faixa.append(
            f'<clipitem id="c{fid}" premiereChannelType="mono"><masterclipid>m{fid}</masterclipid>'
            f"<name>{escape(nome)}</name><enabled>TRUE</enabled><duration>{da}</duration>{rate}<start>{ini}</start>"
            f'<end>{ini + da}</end><in>0</in><out>{da}</out><file id="{fid}"/><sourcetrack><mediatype>audio</mediatype>'
            f"<trackindex>1</trackindex></sourcetrack>{lbl(personagem)}</clipitem>")
        marcadores.append(f"<marker><name>{escape(nome)}</name><comment>{escape(personagem)} · cor {cor[personagem]}</comment>"
                          f"<in>{ini}</in><out>-1</out></marker>")
        t += d + INTERVALO
    total = quadro - round(INTERVALO * tb)
    fim_t = "<enabled>TRUE</enabled><locked>FALSE</locked>"
    trilhas = (f'<track currentExplodedTrackIndex="0" totalExplodedTrackCount="1" premiereTrackType="Mono">'
               f"{''.join(faixa)}{fim_t}<outputchannelindex>1</outputchannelindex></track>")
    projeto = pasta.name
    xml = (f'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="4">\n'
           f"<bin><name>{escape(projeto)} - falas</name><children>{''.join(mestres)}</children></bin>\n"
           f'<sequence id="seq"><name>{escape(projeto)} - vozes</name><duration>{total}</duration>{rate}<in>-1</in>'
           f"<out>-1</out><timecode>{rate}<string>00:00:00:00</string><frame>0</frame><displayformat>NDF</displayformat>"
           f"</timecode>{''.join(marcadores)}<media><video><format><samplecharacteristics>{rate}<width>1920</width>"
           f"<height>1080</height><anamorphic>FALSE</anamorphic><pixelaspectratio>square</pixelaspectratio>"
           f"<fielddominance>none</fielddominance></samplecharacteristics></format><track>{fim_t}</track></video>"
           f"<audio><numOutputChannels>2</numOutputChannels><format><samplecharacteristics><depth>16</depth>"
           f"<samplerate>48000</samplerate></samplecharacteristics></format>{trilhas}</audio></media></sequence>\n</xmeml>\n")
    arq_xml = pasta / f"{projeto}.xml"
    arq_xml.write_text(xml, encoding="utf-8")
    log(f"Montado: \"roteiro completo.mp3\" ({(t - INTERVALO):.0f} s) e \"{arq_xml.name}\" para o Premiere"
        + (f" (faltam {faltam} fala(s), que ficaram de fora)" if faltam else "")
        + " · cores: " + ", ".join(f"{p} = {COR_PT[cor[p]]}" for p in pers))
    try:   # projeto em modo podcast: as duas versões acompanham toda regravação (nunca atrapalha a montagem normal)
        if podcast.ler(pasta)["ligado"]:
            podcast.montar(pasta, carregar_projeto(pasta)["falas"])
    except Exception as e:
        log(f"Aviso: não consegui refazer o podcast: {e}")
    return {"mp3": str(completo), "xml": str(arq_xml), "cores": {p: cor[p] for p in pers}}


# labels do Premiere SEM as que ele usa por padrão (Caribbean = áudio, Iris = vídeo, Violet = vídeo com som,
# Lavender = imagem, Forest = sequência, Mango = pasta): assim a cor sempre quer dizer "personagem"
CORES_PREMIERE = ["Rose", "Yellow", "Cerulean", "Magenta", "Green", "Tan", "Purple", "Teal", "Brown", "Blue"]
COR_PT = {"Rose": "rosa", "Yellow": "amarelo", "Cerulean": "azul-céu", "Magenta": "magenta", "Green": "verde",
          "Tan": "bege", "Purple": "roxo", "Teal": "verde-água", "Brown": "marrom", "Blue": "azul"}


def janelas_explorer():
    """{hwnd: título} das janelas do Explorador de Arquivos abertas agora."""
    import ctypes
    from ctypes import wintypes
    u, r = ctypes.windll.user32, {}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cada(h, _):
        c = ctypes.create_unicode_buffer(64)
        u.GetClassNameW(h, c, 64)
        if c.value == "CabinetWClass" and u.IsWindowVisible(h):
            t = ctypes.create_unicode_buffer(300)
            u.GetWindowTextW(h, t, 300)
            r[h] = t.value
        return True
    u.EnumWindows(cada, 0)
    return r


def trazer_explorer(antes, nome, espera=4.0):
    """O Windows não deixa um programa em segundo plano (o servidor) pôr janela na frente: a pasta abria atrás e
    parecia que o botão não fazia nada. Acha a janela nova (ou a que já estava aberta nessa pasta) e traz para a frente."""
    import ctypes
    u, fim = ctypes.windll.user32, time.time() + espera
    while time.time() < fim:
        agora = janelas_explorer()
        h = next((h for h in agora if h not in antes), None) or next(
            (h for h, t in agora.items() if t == nome or t.startswith(nome + " ")), None)
        if h:
            # a janela nasce antes de terminar de carregar (no "/select" o Explorer ainda mexe nela depois): insiste
            # até ela ficar mesmo na frente
            for _ in range(8):
                time.sleep(0.3)
                if u.IsIconic(h):
                    u.ShowWindow(h, 9)              # SW_RESTORE (se estava minimizada)
                u.keybd_event(0x12, 0, 0, 0)        # toque no Alt: libera a troca de janela da frente
                u.keybd_event(0x12, 0, 2, 0)
                u.SetForegroundWindow(h)
                time.sleep(0.25)
                if u.GetForegroundWindow() == h:
                    return True
            return False
        time.sleep(0.2)
    return False


# ---------- Salvar o XML onde a pessoa quiser (20/11/2026, padrão da skill xml-premiere) ----------
# Murilo: "quero que seja possivel o usuario escolher onde quer salvar o XML final... mover os arquivos caso o usuario
# queira sem que isso quebre nada". A entrega sai SEMPRE assim:
#   <pasta escolhida>\<Projeto>.xml            <- o XML fora
#   <pasta escolhida>\Arquivos - <Projeto>\    <- todos os áudios que ele cita, em WAV
# O XML só aponta para dentro de "Arquivos - <Projeto>": é uma cópia independente. Mexer na pasta do projeto do app
# não quebra a entrega, e mover a entrega inteira não quebra o app (o Premiere só pede para relocalizar).
_PS_PASTA = r'''
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -TypeDefinition @"
using System; using System.Runtime.InteropServices;
public static class EscolhePasta {
 [ComImport, Guid("DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7")] class FOD {}
 [ComImport, Guid("42f85136-db7e-439c-85f1-e4075d135fc8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
 interface IFileDialog {
  [PreserveSig] int Show(IntPtr parent);
  void SetFileTypes(uint c, IntPtr f); void SetFileTypeIndex(uint i); void GetFileTypeIndex(out uint i);
  void Advise(IntPtr p, out uint c); void Unadvise(uint c);
  void SetOptions(uint o); void GetOptions(out uint o);
  void SetDefaultFolder(IShellItem si); void SetFolder(IShellItem si);
  void GetFolder(out IShellItem si); void GetCurrentSelection(out IShellItem si);
  void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string n); void GetFileName([MarshalAs(UnmanagedType.LPWStr)] out string n);
  void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string t); void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string t);
  void SetFileNameLabel([MarshalAs(UnmanagedType.LPWStr)] string t); void GetResult(out IShellItem si);
 }
 [ComImport, Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
 interface IShellItem {
  void BindToHandler(IntPtr pbc, ref Guid bhid, ref Guid riid, out IntPtr ppv); void GetParent(out IShellItem si);
  void GetDisplayName(uint sigdn, [MarshalAs(UnmanagedType.LPWStr)] out string name);
 }
 [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
 static extern void SHCreateItemFromParsingName(string path, IntPtr pbc, ref Guid riid, out IShellItem si);
 [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
 public static string Escolher(string titulo, string inicial) {
  var d = (IFileDialog)new FOD();
  d.SetOptions(0x20 | 0x40 | 0x800);
  d.SetTitle(titulo); d.SetOkButtonLabel("Salvar aqui");
  if (!String.IsNullOrEmpty(inicial) && System.IO.Directory.Exists(inicial)) {
   var g = typeof(IShellItem).GUID; IShellItem si; SHCreateItemFromParsingName(inicial, IntPtr.Zero, ref g, out si); d.SetFolder(si); }
  if (d.Show(GetForegroundWindow()) != 0) return "";
  IShellItem r; d.GetResult(out r); string p; r.GetDisplayName(0x80058000, out p); return p;
 }
}
"@
[EscolhePasta]::Escolher($env:GV_TITULO, $env:GV_INICIAL)
'''


def escolher_pasta(titulo, inicial=""):
    """Janela do Windows para escolher uma pasta (a moderna, com atalhos e busca). "" = a pessoa cancelou."""
    env = {**os.environ, "GV_TITULO": titulo, "GV_INICIAL": str(inicial or "")}

    def pra_frente():   # servidor em segundo plano: o Windows abria a janela ATRÁS (testado em 20/11/2026)
        import ctypes
        u = ctypes.windll.user32
        for _ in range(60):
            time.sleep(0.2)
            h = u.FindWindowW(None, titulo)
            if h:
                for _ in range(10):
                    u.keybd_event(0x12, 0, 0, 0)   # toque no Alt: libera a troca de janela da frente
                    u.keybd_event(0x12, 0, 2, 0)
                    u.SetForegroundWindow(h)
                    time.sleep(0.2)
                    if u.GetForegroundWindow() == h:
                        return
                return
    threading.Thread(target=pra_frente, daemon=True).start()
    r = subprocess.run(["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-Command", _PS_PASTA],
                       capture_output=True, env=env, creationflags=SEM_JANELA, timeout=3600)
    saida = r.stdout.decode("utf-8", "replace").strip().splitlines()
    if r.returncode != 0 and not saida:
        raise RuntimeError("não consegui abrir a janela de escolher pasta: " + r.stderr.decode("utf-8", "replace")[-200:])
    p = saida[-1].strip() if saida else ""
    return p if p and pathlib.Path(p).is_dir() else ""


def exportar_xml(xml_origem, destino):
    """Copia a entrega para `destino`: <Projeto>.xml fora + "Arquivos - <Projeto>" com cada áudio citado, em WAV 48 kHz.
    Devolve o caminho do XML novo. Refazer a exportação no mesmo lugar substitui a entrega anterior desse projeto."""
    from urllib.parse import quote, unquote
    from xml.sax.saxutils import escape
    xml_origem, destino = pathlib.Path(xml_origem), pathlib.Path(destino)
    if destino.resolve() == SAIDA.resolve() or SAIDA.resolve() in destino.resolve().parents:
        # dentro da pasta de projetos do app: sobrescreveria o próprio XML do projeto (revisão de 23/11/2026)
        raise RuntimeError("escolha uma pasta fora da pasta de projetos do Gerador (ex.: a pasta do projeto do Premiere)")
    projeto = re.sub(r'[<>:"/\\|?*]', "_", xml_origem.stem).strip(" .") or "Vozes"
    pasta_arq = destino / f"Arquivos - {projeto}"
    pasta_arq.mkdir(parents=True, exist_ok=True)
    # lista do que ESTE exportador criou nesta pasta: só isso pode ser apagado depois. A pasta "Arquivos - <Projeto>" é o
    # padrão do Murilo para tudo (vozes, extras de outras ferramentas): nunca apagar WAV que não fomos nós que pusemos.
    registro = pasta_arq / ".gerador-vozes.json"
    nossos = set(ler_json(registro, []))
    texto = xml_origem.read_text(encoding="utf-8")
    url = lambda p: "file://localhost/" + quote(p.resolve().as_posix(), safe="/:")
    novos, usados = {}, set()

    def troca(m):
        fid, corpo = m.group(1), m.group(2)
        u = re.search(r"<pathurl>(.*?)</pathurl>", corpo)
        if not u:
            return m.group(0)
        bruto = unquote(u.group(1).replace("&amp;", "&"))
        origem = pathlib.Path(re.sub(r"^file://(localhost)?/+", "", bruto))
        if not origem.exists():
            raise RuntimeError(f"o áudio \"{origem.name}\" não existe mais na pasta do projeto: gere de novo antes de salvar o XML")
        if origem not in novos:
            base, n = origem.stem, 1
            nome = base + ".wav"
            while nome.lower() in usados:
                n += 1
                nome = f"{base} ({n}).wav"
            usados.add(nome.lower())
            alvo = pasta_arq / nome
            if alvo.exists() and alvo.name not in nossos:   # arquivo de outra pessoa/ferramenta com o mesmo nome: não sobrescreve
                base2, m2 = alvo.stem, 2
                while alvo.exists() and alvo.name not in nossos:
                    alvo = pasta_arq / f"{base2} (gerador {m2}).wav"; m2 += 1
                usados.add(alvo.name.lower())
            subprocess.run(creationflags=SEM_JANELA, check=True, args=[
                str(FFMPEG), "-y", "-v", "error", "-i", str(origem), "-vn", "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", str(alvo)])
            novos[origem] = alvo
        alvo = novos[origem]
        corpo = re.sub(r"<name>.*?</name>", lambda _: f"<name>{escape(alvo.name)}</name>", corpo, count=1)
        corpo = corpo.replace(u.group(0), f"<pathurl>{url(alvo)}</pathurl>")
        corpo = re.sub(r"<samplerate>\d+</samplerate>", "<samplerate>48000</samplerate>", corpo)
        return f'<file id="{fid}">{corpo}</file>'

    texto = re.sub(r'<file id="([^"]+)">(.*?)</file>', troca, texto, flags=re.S)
    # conferência: todo caminho citado existe e fica dentro de "Arquivos - <Projeto>"
    for u in re.findall(r"<pathurl>(.*?)</pathurl>", texto):
        p = pathlib.Path(re.sub(r"^file://(localhost)?/+", "", unquote(u.replace("&amp;", "&"))))
        if not p.exists() or pasta_arq.resolve() not in p.resolve().parents:
            raise RuntimeError(f"conferência falhou: o XML cita um arquivo fora da pasta de entrega ({p})")
    # áudios de uma exportação ANTERIOR do Gerador que não são mais citados saem (só os da nossa lista; o resto fica)
    citados = {p.name for p in novos.values()}
    for nome_velho in nossos - citados:
        (pasta_arq / nome_velho).unlink(missing_ok=True)
    registro.write_text(json.dumps(sorted(citados), ensure_ascii=False), encoding="utf-8")
    xml_novo = destino / f"{projeto}.xml"
    tmp = xml_novo.with_suffix(".xml.tmp")
    tmp.write_text(texto, encoding="utf-8")
    tmp.replace(xml_novo)
    return xml_novo


def nome_arquivo(n, personagem):
    return f"{n:03d} - " + re.sub(r'[<>:"/\\|?*]', "_", personagem).strip(" .") + ".mp3"


TRABALHO = {"rodando": False, "log": [], "pasta": "", "feitas": 0, "total": 0, "montado": None, "arquivos": [],
            "parar": False, "tipo": "", "agora": "", "projeto": "", "gasto": 0, "inicio": 0}
TRAVA_TRABALHO = threading.Lock()


# ---------------------------------------------------------------- projetos (tela Corrigir)
def trocar(origem, destino, tentativas=10):
    """origem.replace(destino) que aguenta o arquivo estar aberto por um instante (a tela lendo o projeto, o player
    tocando o mp3): no Windows isso dá "acesso negado" e a regravação já paga se perdia."""
    for k in range(tentativas):
        try:
            return pathlib.Path(origem).replace(destino)
        except PermissionError:
            if k == tentativas - 1:
                raise
            time.sleep(0.2)


def guardado(pasta, stem, rotulo=""):
    """caminho livre em 'versões antigas' (data + hora; nunca apaga um backup que já está lá)"""
    antigos = pasta / "versões antigas"
    antigos.mkdir(exist_ok=True)
    base = f"{stem} ({(rotulo + ' ') if rotulo else ''}{time.strftime('%d-%m %H%M%S')})"
    p, n = antigos / f"{base}.mp3", 2
    while p.exists():
        p, n = antigos / f"{base} {n}.mp3", n + 1
    return p


def salvar_projeto(pasta, pj):
    pj["atualizado"] = time.strftime("%Y-%m-%d %H:%M:%S")
    tmp = pasta / "projeto.json.tmp"
    tmp.write_text(json.dumps(pj, indent=1, ensure_ascii=False), encoding="utf-8")
    trocar(tmp, pasta / "projeto.json")


def carregar_projeto(pasta):
    """projeto.json; projeto antigo (sem ele) é remontado pelo roteiro.txt, ainda sem saber as vozes."""
    pj = ler_json(pasta / "projeto.json", None)
    if pj:
        pj.setdefault("versoes", {})
        pj.setdefault("vozes", {})
        return pj
    falas, atual = [], None
    arq = pasta / "roteiro.txt"
    for linha in (arq.read_text(encoding="utf-8").splitlines() if arq.exists() else []):
        m = re.match(r"^(\d{3}) ([^:\n]+): (.*)$", linha)
        if m:
            atual = {"personagem": m.group(2), "texto": m.group(3)}
            falas.append(atual)
        elif atual is not None:
            atual["texto"] += "\n" + linha
    for i, f in enumerate(falas, 1):
        f["arquivo"] = nome_arquivo(i, f["personagem"])
        f["voz"] = None
    return {"titulo": pasta.name, "falas": falas, "vozes": {}, "versoes": {}}


def pasta_projeto(nome):
    p = (SAIDA / nome).resolve()
    if SAIDA.resolve() not in p.parents or not p.is_dir():
        raise RuntimeError("projeto não encontrado")
    return p


# medir a duração abre um programa à parte (ffprobe: até 0,6 s cada neste PC). Fica guardada no disco: o mesmo arquivo nunca
# é medido duas vezes, nem depois de fechar o app. Só muda se o arquivo mudar (tamanho + data).
ARQ_DURACOES = DADOS / "duracoes.json"
_DURACOES = None
_DUR_TRAVA = threading.Lock()


def _duracoes():
    global _DURACOES
    if _DURACOES is None:
        _DURACOES = ler_json(ARQ_DURACOES, {})
    return _DURACOES


def _gravar_duracoes():
    with _DUR_TRAVA:
        dados = dict(_duracoes())
        if len(dados) > 5000:   # não cresce para sempre
            dados = dict(list(dados.items())[-3000:])
        tmp = ARQ_DURACOES.with_suffix(f".{threading.get_ident()}.tmp")
        try:
            tmp.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
            tmp.replace(ARQ_DURACOES)
        except OSError:
            tmp.unlink(missing_ok=True)


def _chave_dur(p, st):
    return f"{p}|{st.st_size}|{st.st_mtime_ns}"


def duracao_cache(p, gravar=True):
    try:
        st = p.stat()
    except OSError:
        return 0.0
    chave = _chave_dur(p, st)
    d = _duracoes().get(chave)
    if d is None:
        d = round(duracao(p), 2)
        if FFPROBE:   # sem ffprobe o 0 não vale como medida
            _duracoes()[chave] = d
            if gravar:
                _gravar_duracoes()
    return d


def medir_varios(arquivos):
    """mede de uma vez, em paralelo, o que ainda não tem duração guardada (abrir projeto não espera um por um)"""
    from concurrent.futures import ThreadPoolExecutor
    faltam = []
    for p in arquivos:
        try:
            if _chave_dur(p, p.stat()) not in _duracoes():
                faltam.append(p)
        except OSError:
            pass
    if faltam:
        with ThreadPoolExecutor(6) as ex:
            list(ex.map(lambda x: duracao_cache(x, gravar=False), faltam))
        _gravar_duracoes()


def aquecer():
    """ao abrir o app: já mede todos os projetos em segundo plano. Quando ele clicar, está pronto."""
    try:
        for proj in listar_projetos():
            pasta = SAIDA / proj["nome"]
            medir_varios([pasta / f["arquivo"] for f in carregar_projeto(pasta)["falas"] if f.get("arquivo")])
    except Exception as e:
        print("aquecer:", e, flush=True)


ABREVIACOES = {"dr.", "dra.", "mr.", "mrs.", "ms.", "sr.", "sra.", "jr.", "st.", "vs.", "etc.", "e.g.", "i.e.", "prof.",
               "no.", "u.s.", "a.m.", "p.m."}


def frases_de(texto):
    """divide em frases (a tela usa a MESMA regra): parágrafo e depois . ! ? … — sem cortar em "Dr." / "Mr." / "J." """
    out = []
    for par in (texto or "").split("\n"):
        doparagrafo = []
        for p in re.split(r"(?<=[.!?…])\s+", par.strip()):
            p = p.strip()
            if not p:
                continue
            ult = doparagrafo[-1].split()[-1].lower() if doparagrafo else ""
            if ult and (ult in ABREVIACOES or re.fullmatch(r"[a-z]\.", ult)):
                doparagrafo[-1] += " " + p   # "I am Dr." + "Anika..." = uma frase só
            else:
                doparagrafo.append(p)
        out += doparagrafo
    return out


def listar_projetos():
    itens = []
    medir_varios([x / "roteiro completo.mp3" for x in SAIDA.iterdir() if x.is_dir() and (x / "roteiro completo.mp3").exists()])
    for p in (x for x in SAIDA.iterdir() if x.is_dir()):
        if not ((p / "projeto.json").exists() or (p / "roteiro.txt").exists()):
            continue
        pj = carregar_projeto(p)
        comp = p / "roteiro completo.mp3"
        dur = duracao_cache(comp) if comp.exists() else sum(duracao_cache(p / f["arquivo"]) for f in pj["falas"])
        # data = da última vez que um áudio do projeto foi gerado/regravado (a data da pasta muda por qualquer coisa)
        quando = max((x.stat().st_mtime for x in p.glob("*.mp3") if not x.name.startswith("_")), default=p.stat().st_mtime)
        itens.append({"nome": p.name, "falas": len(pj["falas"]), "duracao": dur, "ts": quando,
                      "quando": time.strftime("%d/%m %H:%M", time.localtime(quando))})
    return sorted(itens, key=lambda x: x["ts"], reverse=True)


def detalhar_projeto(nome):
    pasta = pasta_projeto(nome)
    pj = carregar_projeto(pasta)
    medir_varios([pasta / f["arquivo"] for f in pj["falas"] if f.get("arquivo")])
    for f in pj["falas"]:
        arq = pasta / f["arquivo"]
        f["existe"] = arq.exists()
        f["duracao"] = duracao_cache(arq) if f["existe"] else 0
        f["frases"] = frases_de(f["texto"])
        f["versoes"] = len(pj["versoes"].get(f["arquivo"], []))
        ult = (pj["versoes"].get(f["arquivo"]) or [{}])[-1]
        f["ultima_versao"] = ult.get("quando", "")
        f["v"] = int(arq.stat().st_mtime) if f["existe"] else 0   # muda a cada regravação (o player recarrega)
    pj["pasta"] = str(pasta)
    pj["tem_completo"] = (pasta / "roteiro completo.mp3").exists()
    pj["v_completo"] = int((pasta / "roteiro completo.mp3").stat().st_mtime) if pj["tem_completo"] else 0
    pj["xml"] = str(pasta / f"{pasta.name}.xml") if (pasta / f"{pasta.name}.xml").exists() else ""
    pj["podcast"] = podcast.estado_para_tela(pasta)
    return pj


def nome_da_pasta(titulo):
    # título "." / ".." / "con" / só pontos: a pasta ia parar fora de "saida" (ou ser recusada pelo Windows)
    limpo = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", titulo or "").strip(" .")[:80].strip(" .")
    if not limpo or re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", limpo):
        limpo = time.strftime("roteiro %Y-%m-%d %H%M")
    return limpo


def custo_gerar(titulo, falas, mapa):
    """quantos caracteres o Gerar vai pagar de verdade: o que já tem áudio com o mesmo texto e voz (em qualquer posição) é 0"""
    pasta = SAIDA / nome_da_pasta(titulo)
    assin = ler_json(pasta / "assinaturas.json", {})
    prontas = {s for nome, s in assin.items() if tem_audio(pasta / nome)}
    total, novas = 0, 0
    m = motor()
    clonados = ler_json(CLONES, {}) if m["tipo"] == "heygen" else ler_json(CLONES_ELEVEN, {}).get(m["conta"][7:], {})
    precisam, ja_feitas = set(), prontas_do_projeto(pasta)
    for f in falas:
        texto = (f.get("texto") or "").strip()
        idv = (mapa.get(f.get("personagem")) or {}).get("id")
        if texto and idv and chave_lib(texto, idv) in ja_feitas:
            continue
        vid = voice_id_de(idv)
        if vid and texto:   # fala grande que já foi paga em partes (_parte_*) mas não chegou a ser juntada: não paga de novo
            sig, n = assinatura(texto, vid), len(dividir(texto))
            if n > 1 and all((pasta / f"_parte_{sig}_{k}_{n}.mp3").exists() for k in range(n)):
                continue
        if texto and not (vid and assinatura(texto, vid) in prontas):
            total += len(texto)
            novas += 1
            if idv and not idv.startswith("hg:") and idv not in clonados:
                precisam.add(idv)           # voz da biblioteca/anexo que ainda NÃO existe no HeyGen: vai gastar uma vaga
    r = {"total": total, "falas": novas, "clones_novos": len(precisam)}
    if precisam and m["tipo"] == "heygen":
        usadas = clones_no_heygen()
        if usadas is not None:
            limite = int(ler_json(CONFIG, {}).get("limite_clones") or 70)
            r.update(clones_usados=usadas, clones_limite=limite, clones_vagas=max(0, limite - usadas))
    return r


def gerar(titulo, falas, mapa):
    def log(msg):
        TRABALHO["log"].append(time.strftime("%H:%M:%S ") + msg)

    TRABALHO.update(rodando=True, log=[], feitas=0, total=len(falas), montado=None, arquivos=[], parar=False,
                    tipo="gerar", agora="", gasto=0, inicio=time.time())
    try:
        pasta = SAIDA / nome_da_pasta(titulo)
        pasta.mkdir(parents=True, exist_ok=True)
        TRABALHO["pasta"] = str(pasta)
        TRABALHO["projeto"] = pasta.name
        antigo = ler_json(pasta / "projeto.json", {})
        velhas = {x.get("arquivo"): x for x in antigo.get("falas", [])}
        versoes = antigo.get("versoes", {})
        prontas = set()   # falas que ficaram com o texto/voz NOVOS nesta rodada
        ids, ok, erros, motivo_voz = {}, 0, 0, {}
        for personagem, escolha in mapa.items():
            if TRABALHO.get("parar"):   # 30/11/2026: o Parar esperava preparar TODAS as vozes (~30 s cada) antes de valer
                log(f"Parado por você antes de preparar a voz de {personagem}. Nada foi gasto com as falas.")
                break
            try:
                ids[personagem] = clonar(escolha["id"], escolha.get("nome") or personagem, log)
            except Exception as e:  # um personagem sem voz nao impede os outros
                ids[personagem] = None
                motivo_voz[personagem] = str(e)[:140]
                log(f"ERRO na voz de {personagem}: {e}. Os blocos dele ficam de fora; os outros seguem.")
        # assinatura = texto + voz. Rodar de novo: o que nao mudou e reaproveitado (sem pagar), mesmo que a
        # numeracao tenha mudado; o que mudou (texto editado, outra voz) e gerado de novo.
        arq_ass = pasta / "assinaturas.json"
        assin = ler_json(arq_ass, {})
        # fala acrescentada/tirada/movida: os números mudam e os arquivos trocam de nome. Guarda antes uma cópia de todo
        # áudio que continua valendo: senão, ao abrir espaço, o áudio de uma fala saía do caminho e era pago de novo
        sigs_todas = {assinatura(x["texto"], ids[x["personagem"]]) for x in falas if x["texto"].strip() and ids.get(x["personagem"])}
        reuso = pasta / "_reuso"
        origem_de = {}
        for nome, s in assin.items():
            if s in sigs_todas and (pasta / nome).exists() and s not in origem_de:
                reuso.mkdir(exist_ok=True)
                shutil.copy2(pasta / nome, reuso / f"{s}.mp3")
                origem_de[s] = nome
        versoes_antes = {k: list(v) for k, v in versoes.items()}
        # trocou de conta/modelo: a assinatura muda, mas a fala com o MESMO texto e a MESMA voz da biblioteca continua
        # valendo (só o que é novo ou mudou sai na conta nova). Guarda uma cópia antes de mexer nos arquivos.
        ja_feitas = {}
        precisa = {chave_lib(x["texto"], mapa.get(x["personagem"], {}).get("id")) for x in falas if x["texto"].strip()}
        for k_lib, arq in prontas_do_projeto(pasta).items():
            if k_lib not in precisa or assin.get(arq) in sigs_todas:   # não serve, ou já está guardado pela assinatura
                continue
            reuso.mkdir(exist_ok=True)
            shutil.copy2(pasta / arq, reuso / f"lib_{k_lib}.mp3")
            ja_feitas[k_lib] = arq
        for n, f in enumerate(falas, 1):
            nome_arq = nome_arquivo(n, f["personagem"])
            destino = pasta / nome_arq
            if TRABALHO.get("parar"):   # Parar: o que já foi pago fica; o resto não é pedido
                log(f"Parado por você antes de {nome_arq}. O que ficou pronto está salvo; gere de novo para continuar.")
                break
            TRABALHO["agora"] = nome_arq
            if not f["texto"].strip():
                log(f"{nome_arq} pulada: bloco sem texto")
                TRABALHO["feitas"] = n
                continue
            if not ids.get(f["personagem"]):
                # a voz estava escolhida mas não deu para prepará-la (ex.: HeyGen desconectado): diz o motivo de verdade
                log(f"{nome_arq} pulada: " + (f"não consegui preparar a voz de {f['personagem']} ({motivo_voz[f['personagem']]})"
                                             if f["personagem"] in motivo_voz else f"{f['personagem']} está sem voz escolhida"))
                erros += 1
                TRABALHO["feitas"] = n
                continue
            sig = assinatura(f["texto"], ids[f["personagem"]])
            igual = nome_arq if assin.get(nome_arq) == sig and tem_audio(destino) else ("reuso" if (reuso / f"{sig}.mp3").exists() else None)
            k_lib = chave_lib(f["texto"], mapa.get(f["personagem"], {}).get("id"))
            if not igual and k_lib in ja_feitas:
                if ja_feitas[k_lib] == nome_arq and tem_audio(destino):
                    igual = nome_arq
                else:
                    igual = "reuso"
                    shutil.copyfile(reuso / f"lib_{k_lib}.mp3", reuso / f"{sig}.mp3")

            def tirar_do_caminho():
                if not tem_audio(destino):   # arquivo vazio de uma junção que falhou: não vira "versão antiga"
                    destino.unlink(missing_ok=True)
                    assin.pop(nome_arq, None)
                    return
                if assin.get(nome_arq) in sigs_todas:   # este áudio só vai mudar de lugar: a cópia está guardada, não é versão antiga
                    destino.unlink()
                    assin.pop(nome_arq, None)
                    versoes.pop(nome_arq, None)
                    return
                # o audio velho sai do caminho ANTES (se a nova geracao falhar, nao fica o audio errado no lugar) e
                # entra no "↶ Desfazer" da tela Corrigir (inclusive o que tinha sido corrigido lá)
                g = guardado(pasta, destino.stem)
                trocar(destino, g)
                assin.pop(nome_arq, None)
                vel = velhas.get(nome_arq)
                if vel:
                    versoes.setdefault(nome_arq, []).append({"arquivo": f"versões antigas/{g.name}", "texto": vel.get("texto", ""),
                                                             "voz": vel.get("voz"), "quando": time.strftime("%d/%m %H:%M")})
            if igual == nome_arq:
                log(f"{nome_arq} já existe igual, pulando")
                ok += 1
                prontas.add(n)
            elif igual:
                if destino.exists():
                    tirar_do_caminho()
                shutil.copyfile(reuso / f"{sig}.mp3", destino)
                de = origem_de.get(sig)
                assin[nome_arq] = sig
                if de and de != nome_arq and versoes_antes.get(de):   # o Desfazer acompanha o áudio
                    versoes[nome_arq] = versoes_antes[de]
                log(f"{nome_arq} reaproveitada (mesmo texto e voz, sem pagar)")
                ok += 1
                prontas.add(n)
            else:
                if destino.exists():
                    tirar_do_caminho()
                    log(f"{nome_arq} mudou (texto ou voz): gerando de novo (a versão anterior foi para \"versões antigas\")")
                try:
                    pedacos, motores = [], set()
                    trechos = dividir(f["texto"])
                    if len(trechos) > 1:
                        log(f"{nome_arq}: texto grande, gerando em {len(trechos)} partes")
                    for k, trecho in enumerate(trechos):
                        parte = pasta / f"_parte_{sig}_{k}_{len(trechos)}.mp3"
                        if parte.exists() and parte.stat().st_size > 0:  # parte paga numa tentativa anterior
                            pedacos.append(parte)
                            continue
                        # UMA chamada por trecho, sem repetir sozinho (cada chamada gasta cota)
                        motores.add(falar(trecho, ids[f["personagem"]], parte))
                        TRABALHO["gasto"] += len(trecho)
                        pedacos.append(parte)
                    juntar(pedacos, destino)
                    assin[nome_arq] = sig
                    arq_ass.write_text(json.dumps(assin, indent=1, ensure_ascii=False), encoding="utf-8")
                    log(f"{nome_arq} pronta (motor: {', '.join(sorted(motores))})")
                    ok += 1
                    prontas.add(n)
                except Exception as e:
                    log(f"ERRO em {nome_arq}: {e}")
                    erros += 1
            TRABALHO["feitas"] = n
        shutil.rmtree(reuso, ignore_errors=True)
        # arquivos de uma versao anterior do roteiro (numeracao/personagem que nao existe mais): tira do caminho
        atuais = {nome_arquivo(i, x["personagem"]) for i, x in enumerate(falas, 1)}
        velhos = [p for p in pasta.glob("*.mp3") if p.name not in atuais and not p.name.startswith("_")
                  and p.name != "roteiro completo.mp3"]
        if velhos:
            for p in velhos:
                if assin.get(p.name) in sigs_todas:   # só mudou de número: o áudio continua em uso
                    p.unlink()
                else:
                    trocar(p, guardado(pasta, p.stem))
                assin.pop(p.name, None)
                versoes.pop(p.name, None)
            log("Arquivos de falas que saíram ou mudaram de número foram arrumados")
        arq_ass.write_text(json.dumps(assin, indent=1, ensure_ascii=False), encoding="utf-8")
        # projeto.json: o que a tela Corrigir precisa (texto de cada fala, voz usada, versões guardadas).
        # Fala que NÃO foi refeita agora (Parar, voz com erro) e cujo áudio velho continua lá: fica registrada com o
        # texto/voz DO ÁUDIO (senão a tela Corrigir acharia que já está com o texto novo e a mudança se perderia)
        def registro(i, x):
            arq = nome_arquivo(i, x["personagem"])
            vel = velhas.get(arq)
            if i not in prontas and vel and (pasta / arq).exists():
                return {"personagem": x["personagem"], "texto": vel.get("texto", x["texto"]), "arquivo": arq, "voz": vel.get("voz")}
            return {"personagem": x["personagem"], "texto": x["texto"], "arquivo": arq,
                    "voz": (mapa.get(x["personagem"]) or {}).get("id")}
        regs = [registro(i, x) for i, x in enumerate(falas, 1)]
        salvar_projeto(pasta, {
            "titulo": pasta.name, "versoes": versoes,
            "vozes": {p: {"id": m["id"], "nome": m.get("nome") or p} for p, m in mapa.items()},
            "falas": regs})
        (pasta / "roteiro.txt").write_text("\n".join(f"{i:03d} {f['personagem']}: {f['texto']}" for i, f in
                                                    enumerate(regs, 1)), encoding="utf-8")
        try:
            TRABALHO["montado"] = montar(pasta, falas, log)
        except Exception as e:  # a montagem nunca pode estragar as falas ja geradas
            log(f"ERRO ao montar o áudio completo/XML: {e}")
        TRABALHO["arquivos"] = [{"nome": nome_arquivo(i, x["personagem"]), "personagem": x["personagem"]}
                                for i, x in enumerate(falas, 1) if (pasta / nome_arquivo(i, x["personagem"])).exists()]
        log(f"FIM: {ok} de {len(falas)} prontas" + (f", {erros} com erro (gere de novo depois de corrigir: "
                                                     "só o que faltou é gerado)" if erros else ""))
    except Exception as e:
        log(f"PAROU: {e}")
    finally:   # aconteça o que acontecer, o app nunca fica preso em "gerando…"
        TRABALHO["rodando"] = False


# ---------------------------------------------------------------- corrigir (regravar trechos)
class Alinhador:
    """Mantém o alinhar.py aberto (o modelo carrega uma vez). Um pedido por vez."""

    ESPERA = 600   # segundos: fala longa no processador (sem placa de vídeo) demora; travado de verdade passa disso

    def __init__(self):
        self.proc = None
        self.trava = threading.Lock()
        self.respostas = None
        self.log = None

    def _abrir(self):
        import queue
        exe = pathlib.Path(sys.executable)
        py = exe.with_name("python.exe") if exe.with_name("python.exe").exists() else exe
        if self.log is None:   # um arquivo de log só (antes abria um novo a cada reinício e nunca fechava)
            self.log = open(DADOS / "alinhar.log", "a", encoding="utf-8")
        self.proc = subprocess.Popen([str(py), "-I", str(APP / "alinhar.py")], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=self.log,
                                     text=True, encoding="utf-8", bufsize=1, creationflags=SEM_JANELA)
        fila, proc = queue.Queue(), self.proc

        def ler():   # lê as respostas numa linha separada: assim dá para desistir se o analisador travar
            for linha in proc.stdout:
                fila.put(linha.strip())
            fila.put(None)
        threading.Thread(target=ler, daemon=True).start()
        self.respostas = fila

    RECUSOU = False   # ele disse "não" para instalar o Whisper: não pergunta de novo até reabrir o app

    def _garantir_whisper(self, py, perguntar=True):
        """No PC de outro editor o Whisper (karaokê) pode não estar instalado: usa o instalador do Duck Right Click,
        que PERGUNTA antes ("precisa baixar X GB, posso?") e mostra o andamento."""
        teste = subprocess.run([str(py), "-c", "import faster_whisper"], capture_output=True, creationflags=SEM_JANELA)
        if teste.returncode == 0:
            return
        if Alinhador.RECUSOU or not perguntar:   # análise em segundo plano nunca abre a pergunta de instalar sozinha
            raise RuntimeError("karaokê desligado: o Whisper não está instalado (as correções regravam a fala inteira)")
        # 24/11/2026: o instalador da base do Duck (o Duck Manager instala sozinha junto com o Gerador); o do Right Click é reserva
        loc = os.environ.get("LOCALAPPDATA", "")
        garantir = next((g for g in (pathlib.Path(loc, "DuckBase", "rightclick", "garantir.py"),
                                     pathlib.Path(loc, "DuckRightClick", "rightclick", "garantir.py")) if g.exists()), None)
        if not garantir:
            raise RuntimeError("o karaokê precisa do Whisper: abra o Duck Manager (ele prepara sozinho a base do Duck) e tente de novo")
        r = subprocess.run([str(py.with_name("pythonw.exe") if py.with_name("pythonw.exe").exists() else py), str(garantir), "transcrever"],
                           capture_output=True, text=True, creationflags=SEM_JANELA)
        if r.returncode == 2:
            Alinhador.RECUSOU = True
            raise RuntimeError("karaokê desligado: você preferiu não instalar o Whisper (as correções regravam a fala inteira)")
        if r.returncode != 0:
            raise RuntimeError("não consegui instalar o Whisper: " + (r.stderr or "").strip()[-200:])

    def pedir(self, pedido, perguntar=True):
        import queue
        with self.trava:
            for tentativa in range(2):   # 25/11/2026: o analisador às vezes fecha no meio (GPU falhou): abre outro e tenta 1x
                if self.proc is None or self.proc.poll() is not None:
                    exe = pathlib.Path(sys.executable)
                    self._garantir_whisper(exe.with_name("python.exe") if exe.with_name("python.exe").exists() else exe, perguntar)
                    self._abrir()
                try:
                    self.proc.stdin.write(json.dumps(pedido, ensure_ascii=False) + "\n")
                    self.proc.stdin.flush()
                    resp = self.respostas.get(timeout=self.ESPERA)
                except queue.Empty:
                    self.fechar()   # travou: mata (o próximo pedido abre outro) em vez de deixar o app preso para sempre
                    resp = "erro o analisador travou (demorou mais de 10 min)"
                except OSError:
                    resp = None     # o processo já tinha morrido: a escrita falha
                if resp is not None:
                    break
                print("analisador fechou no meio: abrindo outro e tentando de novo", flush=True)
                self.fechar()
        if resp != "ok":
            raise RuntimeError("não consegui analisar o áudio: " + (resp or "o analisador fechou (veja alinhar.log)"))

    def fechar(self):
        try:
            if self.proc and self.proc.poll() is None:
                self.proc.kill()
        except Exception:
            pass


ALINHADOR = Alinhador()


ALIN_TRAVA = threading.Lock()


def alinhar_fala(pasta, pj, i, perguntar=True):
    """Frases da fala i com o segundo em que começam/terminam no áudio atual (guardado em .alinhamento).
    Uma análise por vez: se duas telas pedem a mesma fala, a segunda espera e aproveita o resultado da primeira."""
    with ALIN_TRAVA:
        return _alinhar_fala(pasta, pj, i, perguntar)


def chave_alinhamento(pasta, f):
    arq = pasta / f["arquivo"]
    st = arq.stat()
    frases = [sem_tags(x) for x in frases_de(f["texto"])]   # emoção [whispers] não é falada: o Whisper não pode procurá-la
    return frases, f"{st.st_size}-{st.st_mtime_ns}-" + hashlib.sha1(json.dumps(frases).encode()).hexdigest()[:10], \
        pasta / ".alinhamento" / (f["arquivo"] + ".json")


def alinhamento_pronto(pasta, f):
    """o alinhamento já guardado DESTE áudio e DESTE texto (ou None); não analisa nada"""
    try:
        _, chave, cache = chave_alinhamento(pasta, f)
    except OSError:
        return None
    feito = ler_json(cache, None)
    return feito if feito and feito.get("chave") == chave else None


def _alinhar_fala(pasta, pj, i, perguntar=True):
    f = pj["falas"][i]
    arq = pasta / f["arquivo"]
    if not arq.exists():
        raise RuntimeError("o áudio desta fala ainda não existe")
    frases, chave, cache = chave_alinhamento(pasta, f)
    feito = ler_json(cache, None)
    if feito and feito.get("chave") == chave:
        return feito
    cache.parent.mkdir(exist_ok=True)
    ALINHADOR.pedir({"audio": str(arq), "frases": frases, "saida": str(cache), "chave": chave}, perguntar)
    feito = ler_json(cache, None)
    if not feito or feito.get("chave") != chave:   # resposta de outro pedido: nunca usar tempos do áudio velho
        raise RuntimeError("o analisador devolveu o resultado de outro áudio; tente de novo")
    return feito


PREPARANDO = {"projeto": "", "feitas": 0, "total": 0, "vez": 0}


def preparar_projeto(nome):
    """Ao abrir um projeto na tela Corrigir: analisa todas as falas em segundo plano (o karaokê fica pronto
    sem espera). Já analisadas são puladas na hora (ficam guardadas)."""
    try:
        pasta = pasta_projeto(nome)
        pj = carregar_projeto(pasta)
        PREPARANDO.update(projeto=nome, feitas=0, total=len(pj["falas"]), vez=PREPARANDO.get("vez", 0) + 1)
        vez = PREPARANDO["vez"]
        for i, f in enumerate(pj["falas"]):
            if PREPARANDO["vez"] != vez:   # abriu outro projeto (ou o mesmo de novo, A→B→A): esta rodada para
                return
            if (pasta / f["arquivo"]).exists():
                try:
                    alinhar_fala(pasta, pj, i, perguntar=False)
                except Exception as e:
                    print(f"preparar {nome} fala {i + 1}: {e}", flush=True)
            if PREPARANDO["vez"] == vez:
                PREPARANDO["feitas"] = i + 1
    except Exception as e:
        print(f"preparar {nome}: {e}", flush=True)


def assinatura(texto, voice_id):   # mesma conta da geração: regerar o projeto não paga de novo o que foi corrigido
    return hashlib.sha1(json.dumps([texto.strip(), voice_id, etiqueta_motor()]).encode()).hexdigest()[:12]


PARTES_PAGAS = []   # partes sintetizadas da fala em andamento (apagadas só quando a fala é aplicada)


def sintetizar(texto, voice_id, destino, log, rotulo):
    """Texto -> mp3 com ElevenLabs v4 (divide em partes se for grande). UMA chamada por parte, sem repetir sozinho."""
    pedacos, trechos = [], dividir(texto)
    for k, trecho in enumerate(trechos):
        # cada parte paga fica guardada pelo texto+voz: se der erro depois (internet, Parar, outra parte), tentar de
        # novo reaproveita o que já foi pago em vez de pagar outra vez
        parte = destino.parent / f"_sint_{assinatura(trecho, voice_id)}_{k}_{len(trechos)}.mp3"
        if parte.exists() and parte.stat().st_size > 0:
            pedacos.append(parte)
            continue
        if TRABALHO.get("parar"):
            raise RuntimeError("parado por você")
        falar(trecho, voice_id, parte)
        TRABALHO["gasto"] += len(trecho)
        pedacos.append(parte)
    for p in pedacos:
        garantir_mp3(p)
    if len(pedacos) == 1:   # juntar() moveria a parte guardada; copia, e a parte só sai quando der tudo certo
        shutil.copyfile(pedacos[0], destino)
    else:
        lista = destino.with_suffix(".txt")
        lista.write_text("".join(linha_concat(p) + "\n" for p in pedacos), encoding="utf-8")
        subprocess.run(creationflags=SEM_JANELA, args=[str(FFMPEG), "-y", "-v", "error", "-f", "concat", "-safe", "0",
                                                       "-i", str(lista), "-c", "copy", str(destino)], check=True)
        lista.unlink()
    PARTES_PAGAS.extend(pedacos)
    log(f"{rotulo}: gravado ({len(texto)} caracteres)")


def emendar(atual, A, B, seg, pre, pos, saida):
    """Troca o trecho [A, B] (segundos) do áudio por 'seg' (sem os silêncios das pontas), com 'pre'/'pos' de
    silêncio para manter o ritmo das pausas originais. seg=None apaga o trecho. Microfades evitam estalo."""
    dur = duracao(atual)
    fmt = "aresample=44100,aformat=sample_fmts=fltp:channel_layouts=mono"
    ins, filtros, partes = ["-i", str(atual)], [], []
    if A > 0.02:
        filtros.append(f"[0:a]{fmt},atrim=0:{A:.3f},asetpts=N/SR/TB,afade=t=out:st={max(0.0, A - 0.01):.3f}:d=0.01[p0]")
        partes.append("[p0]")
    if seg:
        ins += ["-i", str(seg)]
        tira = "silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.03"
        filtros.append(f"[1:a]{fmt},{tira},areverse,{tira},areverse,afade=t=in:d=0.006,areverse,afade=t=in:d=0.012,"
                       f"areverse,adelay={int(round(pre * 1000))}:all=1,apad=pad_dur={pos:.3f}[p1]")
        partes.append("[p1]")
    if B < dur - 0.02:
        filtros.append(f"[0:a]{fmt},atrim=start={B:.3f},asetpts=N/SR/TB,afade=t=in:d=0.01[p2]")
        partes.append("[p2]")
    if not partes:
        raise RuntimeError("o trecho é o áudio inteiro")
    filtros.append("".join(partes) + f"concat=n={len(partes)}:v=0:a=1[out]")
    r = subprocess.run([str(FFMPEG), "-y", "-v", "error", *ins, "-filter_complex", ";".join(filtros), "-map", "[out]",
                        "-ac", "1", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "192k", str(saida)],
                       capture_output=True, text=True, creationflags=SEM_JANELA)
    if r.returncode != 0:
        raise RuntimeError("a emenda falhou: " + (r.stderr or "")[-300:])


def _norm_frase(s):
    # pontuação conta: "Yeah…" e "Yeah" são falados diferente. Só espaços e maiúsculas não mudam o áudio.
    return re.sub(r"\s+", " ", s.lower()).strip()


def plano_fala(f, existe, novo, ped):
    """O que vai ser regravado nesta fala, SEM gastar nada (a tela usa isto para mostrar o custo antes do clique).
    modo: 'nada' | 'inteira' | 'trechos'. 'mapa' diz, para cada frase do texto novo, qual era a frase velha (-1 = nova)."""
    import difflib
    fv, fn = frases_de(f["texto"].strip()), frases_de(novo)
    tudo = {"modo": "inteira", "chars": len(novo), "mudadas": list(range(len(fn))), "frases": fn,
            "mapa": [-1] * len(fn), "juntas": []}
    if ped.get("inteira") or not existe:
        return tudo
    entende = modelo_entende_tags()
    # emoção vale até a próxima: pôr/tirar/trocar uma emoção muda o tom do resto da fala -> regrava a fala inteira
    # (antes só a frase da etiqueta mudava e o resto ficava com o tom velho; revisão de 23/11/2026)
    if entende and TAG_RE.findall(f["texto"]) != TAG_RE.findall(novo):
        return tudo
    chave_fr = (lambda x: _norm_frase(x)) if entende else (lambda x: _norm_frase(sem_tags(x)))   # modelo que ignora emoção: não paga por ela
    ops = difflib.SequenceMatcher(None, [chave_fr(x) for x in fv], [chave_fr(x) for x in fn], autojunk=False).get_opcodes()
    mapa = [-1] * len(fn)
    for tag, i1, i2, j1, j2 in ops:
        if tag == "equal":
            for k in range(j2 - j1):
                mapa[j1 + k] = i1 + k
    regioes = [[i1, i2, j1, j2] for tag, i1, i2, j1, j2 in ops if tag != "equal"]
    for r in ped.get("refazer") or []:   # mesma frase, outra tomada (índice no texto novo)
        if 0 <= r < len(fn) and mapa[r] >= 0:
            regioes.append([mapa[r], mapa[r] + 1, r, r + 1])
    for o in ped.get("refazer_velho") or []:   # idem, pelo número da frase ORIGINAL (a tela marca assim: editar não bagunça)
        for r, m in enumerate(mapa):
            if m == o:
                regioes.append([o, o + 1, r, r + 1])
    if not regioes:
        return {**tudo, "modo": "nada", "chars": 0, "mudadas": [], "mapa": mapa}
    regioes.sort()
    juntas = [regioes[0]]
    for r in regioes[1:]:
        u = juntas[-1]
        if r[0] <= u[1]:   # encostadas/sobrepostas: um pedido só (a emenda fica mais natural)
            u[1], u[2], u[3] = max(u[1], r[1]), min(u[2], r[2]), max(u[3], r[3])
        else:
            juntas.append(r)
    chars = sum(len(" ".join(fn[j1:j2])) for _, _, j1, j2 in juntas)
    if chars > 0.6 * max(1, len(novo)):   # mudou mais da metade: regravar tudo soa mais natural que emendar
        return {**tudo, "mapa": mapa}
    return {"modo": "trechos", "chars": chars, "mudadas": sorted({j for _, _, j1, j2 in juntas for j in range(j1, j2)}),
            "frases": fn, "mapa": mapa, "juntas": juntas}


def alinhamento_incerto(al, fv, juntas):
    """o ouvido não achou as frases com segurança: emendar é arriscado, regrava a fala inteira"""
    F = al["frases"]
    return al["confianca"] < 0.6 or len(F) != len(fv) or any(
        F[k].get("incerta") for r in juntas for k in range(r[0], min(r[1], len(F))))


def incerto_no_cache(pasta, f, pl):
    al = alinhamento_pronto(pasta, f)   # só olha o que já foi analisado (normalmente tudo, ao abrir o projeto)
    return bool(al) and alinhamento_incerto(al, frases_de(f["texto"].strip()), pl["juntas"])


def corrigir_fala(pasta, pj, i, velho, novo, ped, voice_id, saida, log):
    """Grava em 'saida' a fala i corrigida. Só as frases que mudaram (ou que ele pediu de novo) são regravadas e
    emendadas no áudio; volta para a fala inteira quando emendar não é seguro. False = nada mudou."""
    f = pj["falas"][i]
    arq, nome = pasta / f["arquivo"], f["arquivo"]
    pl = plano_fala(f, arq.exists(), novo, ped)
    if pl["modo"] == "nada":
        log(f"{nome}: nada mudou")
        return False
    if pl["modo"] == "inteira":
        motivo = ped.get("motivo") or ("o áudio ainda não existe" if not arq.exists() else "mudou mais da metade, soa mais natural")
        log(f"{nome}: regravando a fala inteira ({motivo})")
        sintetizar(novo, voice_id, saida, log, nome)
        return True
    juntas, fn, fv = pl["juntas"], pl["frases"], frases_de(velho)
    try:
        al = alinhar_fala(pasta, pj, i)
    except Exception as e:   # sem o "ouvido" (Whisper) não dá para emendar com segurança: refaz a fala inteira
        log(f"{nome}: {e}; regravando a fala inteira")
        sintetizar(novo, voice_id, saida, log, nome)
        return True
    F = al["frases"]
    if alinhamento_incerto(al, fv, juntas):
        log(f"{nome}: não achei as frases no áudio com segurança, regravando a fala inteira")
        sintetizar(novo, voice_id, saida, log, nome)
        return True
    atual, lixo = arq, []
    for i1, i2, j1, j2 in sorted(juntas, reverse=True):   # de trás para frente: os tempos de antes continuam valendo
        texto = com_tag_ativa(fn, j1, " ".join(fn[j1:j2]))   # leva junto a emoção que vem de antes
        if i1 < i2:
            A, B = F[i1]["a"], F[i2 - 1]["b"]
            pre, pos = max(0.0, F[i1]["ini"] - A), max(0.0, B - F[i2 - 1]["fim"])
        elif i1 == 0:
            A = B = 0.0
            pre, pos = 0.05, 0.35
        elif i1 >= len(F):
            A = B = al["dur"]
            pre, pos = 0.35, 0.1
        else:
            A = B = F[i1]["a"]
            pre, pos = 0.2, 0.2
        seg = None
        if texto.strip():
            seg = pasta / f"_trecho_{i}_{i1}.mp3"
            sintetizar(texto, voice_id, seg, log, f"{nome} · frase {i1 + 1}" + (f"–{i2}" if i2 - i1 > 1 else ""))
            lixo.append(seg)
        else:
            log(f"{nome} · frase {i1 + 1}: apagada do áudio")
        out = pasta / f"_emenda_{i}_{i1}.mp3"
        emendar(atual, A, B, seg, pre, pos, out)
        if atual != arq:
            lixo.append(atual)
        atual = out
    atual.replace(saida)
    for p in lixo:
        for q in [p] + list(p.parent.glob(p.stem + "_p*.mp3")):
            q.unlink(missing_ok=True)
    return True


def guardar_versao(pasta, pj, f, texto_velho):
    arq = pasta / f["arquivo"]
    antigos = pasta / "versões antigas"
    antigos.mkdir(exist_ok=True)
    destino = guardado(pasta, arq.stem, "antes")
    shutil.copyfile(arq, destino)
    pj["versoes"].setdefault(f["arquivo"], []).append(
        {"arquivo": f"versões antigas/{destino.name}", "texto": texto_velho, "voz": f.get("voz"),
         "quando": time.strftime("%d/%m %H:%M")})


def estimar(nome, corpo):
    """Custo e plano de tudo o que está pendente na tela Corrigir. SEM gastar nada.
    corpo: {edits: {n: texto}, marcas: {n: [idx de frase]}, vozes: {personagem: {id, nome}}}"""
    pasta = pasta_projeto(nome)
    pj = carregar_projeto(pasta)
    falas = pj["falas"]
    vozes = {**pj["vozes"], **{p: v for p, v in (corpo.get("vozes") or {}).items() if v and v.get("id")}}
    por, total = {}, 0
    for i, f in enumerate(falas):
        novo = (corpo.get("edits", {}).get(str(i), f["texto"]) or "").strip()
        ped = {"refazer_velho": [int(x) for x in corpo.get("marcas", {}).get(str(i), [])]}
        v = vozes.get(f["personagem"])
        trocou_agora = bool((corpo.get("vozes") or {}).get(f["personagem"]))
        if v and f.get("voz") and v["id"] != f["voz"] and (not f.get("manter_voz") or trocou_agora):
            ped.update(inteira=True, motivo="voz nova")
        existe = (pasta / f["arquivo"]).exists()
        pl = plano_fala(f, existe, novo, ped) if novo else {"modo": "nada", "chars": 0, "frases": [], "mapa": [], "mudadas": []}
        if pl["modo"] == "trechos" and (incerto_no_cache(pasta, f, pl) or (Alinhador.RECUSOU and not alinhamento_pronto(pasta, f))):
            # a regravação vai cair para a fala INTEIRA (o ouvido não achou as frases com segurança): o custo mostrado
            # tem que ser esse, não o dos trechos
            pl = {**pl, "modo": "inteira", "chars": len(novo), "mudadas": list(range(len(pl["frases"])))}
        if not corpo.get("so_pendentes") or pl["modo"] != "nada" or str(i) in (corpo.get("edits") or {}):
            por[str(i)] = {"modo": pl["modo"], "chars": pl["chars"], "mudadas": pl["mudadas"], "frases": pl["frases"],
                           "mapa": pl["mapa"], "voz_nova": bool(ped.get("inteira"))}
        total += pl["chars"] if pl["modo"] != "nada" else 0
    return {"total": total, "falas": por}


def voice_id_de(id_voz):
    if not id_voz:
        return None
    m = motor()
    if m["tipo"] == "eleven":
        return None if id_voz.startswith("hg:") else ler_json(CLONES_ELEVEN, {}).get(m["conta"][7:], {}).get(id_voz)
    return id_voz[3:] if id_voz.startswith("hg:") else ler_json(CLONES, {}).get(id_voz)


def regravar(nome, pedidos, vozes_novas):
    def log(msg):
        TRABALHO["log"].append(time.strftime("%H:%M:%S ") + msg)

    TRABALHO.update(rodando=True, log=[], feitas=0, total=0, parar=False, tipo="corrigir", agora="", gasto=0,
                    projeto=nome, montado=None, arquivos=[], inicio=time.time())
    try:
        pasta = pasta_projeto(nome)
        TRABALHO["pasta"] = str(pasta)
        pj = carregar_projeto(pasta)
        falas = pj["falas"]
        for p, v in (vozes_novas or {}).items():
            if v and v.get("id"):
                pj["vozes"][p] = {"id": v["id"], "nome": v.get("nome") or p}
        alvo = {int(x["n"]): dict(x) for x in pedidos}
        trocou = {p for p, v in (vozes_novas or {}).items() if v and v.get("id")}
        for i, f in enumerate(falas):   # voz trocada = todas as falas desse personagem regravadas inteiras
            v = pj["vozes"].get(f["personagem"])
            if f.get("manter_voz") and f["personagem"] in trocou:
                f.pop("manter_voz", None)   # ele trocou a voz de novo: agora vale para todas
            if v and f.get("voz") and v["id"] != f["voz"] and not f.get("manter_voz"):
                alvo.setdefault(i, {"n": i}).update(inteira=True, motivo="voz nova")
            elif v and not f.get("voz") and i not in alvo:
                f["voz"] = v["id"]   # projeto antigo: só fica sabendo qual voz é
        TRABALHO["total"] = len(alvo)
        faltam = sorted({falas[i]["personagem"] for i in alvo if not pj["vozes"].get(falas[i]["personagem"])})
        if faltam:
            raise RuntimeError("escolha a voz de: " + ", ".join(faltam))
        ids = {p: clonar(pj["vozes"][p]["id"], pj["vozes"][p].get("nome") or p, log)
               for p in {falas[i]["personagem"] for i in alvo}}
        assin = ler_json(pasta / "assinaturas.json", {})
        ok = 0
        for k, i in enumerate(sorted(alvo)):
            if TRABALHO["parar"]:
                log("Parado por você. O que já foi regravado está salvo.")
                break
            f, ped = falas[i], alvo[i]
            TRABALHO["agora"] = f["arquivo"]
            velho = f["texto"].strip()
            novo = (ped["texto"] if ped.get("texto") is not None else f["texto"]).strip()
            if not novo:
                log(f"{f['arquivo']}: texto vazio, nada feito")
                continue
            tmp = pasta / f"_corrigindo_{i}.mp3"
            PARTES_PAGAS.clear()
            try:
                if corrigir_fala(pasta, pj, i, velho, novo, ped, ids[f["personagem"]], tmp, log):
                    if (pasta / f["arquivo"]).exists():
                        guardar_versao(pasta, pj, f, velho)   # a anterior fica guardada: dá para voltar
                    trocar(tmp, pasta / f["arquivo"])
                    f["texto"], f["voz"] = novo, pj["vozes"][f["personagem"]]["id"]
                    f.pop("manter_voz", None)
                    assin[f["arquivo"]] = assinatura(novo, ids[f["personagem"]])
                    salvar_projeto(pasta, pj)
                    (pasta / "assinaturas.json").write_text(json.dumps(assin, indent=1, ensure_ascii=False), encoding="utf-8")
                    ok += 1
                    for p in PARTES_PAGAS:   # aplicada: as partes guardadas não servem mais
                        p.unlink(missing_ok=True)
            except Exception as e:
                log(f"ERRO em {f['arquivo']}: {e}")
                if tmp.exists():   # já estava pago e pronto: guarda em vez de jogar fora
                    g = guardado(pasta, pathlib.Path(f["arquivo"]).stem, "não aplicada")
                    try:
                        trocar(tmp, g)
                        log(f"   o áudio novo (já pago) ficou guardado em \"versões antigas\\{g.name}\"")
                    except OSError:
                        pass
            finally:
                tmp.unlink(missing_ok=True)
            TRABALHO["feitas"] = k + 1
        salvar_projeto(pasta, pj)
        (pasta / "roteiro.txt").write_text("\n".join(f"{n:03d} {x['personagem']}: {x['texto']}"
                                                     for n, x in enumerate(falas, 1)), encoding="utf-8")
        try:
            TRABALHO["montado"] = montar(pasta, falas, log)
        except Exception as e:
            log(f"ERRO ao montar o áudio completo/XML: {e}")
        log(f"FIM: {ok} fala(s) regravada(s) · gasto real: {TRABALHO['gasto']:,} caracteres".replace(",", "."))
    except Exception as e:
        log(f"PAROU: {e}")
    finally:
        TRABALHO["rodando"] = False


def voltar_versao(nome, i):
    """Volta a fala i para a versão anterior (a atual também fica guardada em 'versões antigas')."""
    pasta = pasta_projeto(nome)
    pj = carregar_projeto(pasta)
    f = pj["falas"][i]
    vs = pj["versoes"].get(f["arquivo"]) or []
    if not vs:
        raise RuntimeError("esta fala não tem versão anterior")
    ult = vs.pop()
    origem = pasta / ult["arquivo"]
    if not origem.exists():
        raise RuntimeError(f"a versão anterior sumiu da pasta ({origem.name})")
    arq = pasta / f["arquivo"]
    if arq.exists():
        trocar(arq, guardado(pasta, arq.stem, "substituída"))
    trocar(origem, arq)
    f["texto"], f["voz"] = ult["texto"], ult.get("voz") or f.get("voz")
    atual = (pj["vozes"].get(f["personagem"]) or {}).get("id")
    if f.get("voz") and atual and f["voz"] != atual:
        f["manter_voz"] = True   # ele quis esta voz antiga NESTA fala: as próximas correções não trocam por conta própria
    else:
        f.pop("manter_voz", None)
    assin = ler_json(pasta / "assinaturas.json", {})
    vid = voice_id_de(f.get("voz"))
    if vid:
        assin[f["arquivo"]] = assinatura(f["texto"], vid)
    else:
        assin.pop(f["arquivo"], None)
    (pasta / "assinaturas.json").write_text(json.dumps(assin, indent=1, ensure_ascii=False), encoding="utf-8")
    salvar_projeto(pasta, pj)
    try:   # a fala já voltou; se só a montagem falhar, avisa sem dar "erro" (senão ele clica de novo e volta 2 versões)
        montar(pasta, pj["falas"], lambda m: None)
    except Exception as e:
        return {"ok": True, "quando": ult.get("quando", ""),
                "aviso": f"A fala voltou, mas não consegui refazer o áudio completo/XML ({str(e)[:120]}). Feche o arquivo se estiver aberto em outro programa e regrave ou desfaça de novo para refazer."}
    return {"ok": True, "quando": ult.get("quando", "")}


# ---------------------------------------------------------------- baixar só um trecho selecionado
def recortar(nome, n, ini_c, fim_c):
    """áudio do trecho do texto (posições em caracteres) da fala n. Com o ouvido (Whisper) o corte é por palavra; sem ele, proporcional."""
    pasta = pasta_projeto(nome)
    f = carregar_projeto(pasta)["falas"][n]
    arq = pasta / f["arquivo"]
    if not arq.exists():
        raise RuntimeError("esta fala ainda não tem áudio")
    texto = f["texto"]
    ini_c, fim_c = max(0, ini_c), min(len(texto), fim_c)
    trecho = texto[ini_c:fim_c].strip()
    if not trecho:
        raise RuntimeError("selecione um trecho do texto")
    dur, a, b, exato = duracao(arq), None, None, False
    try:
        al = alinhar_fala(pasta, carregar_projeto(pasta), n, perguntar=False)
        toks = al.get("tokens")
        if not toks:   # análise antiga, sem as palavras: analisa de novo (local, grátis)
            (pasta / ".alinhamento" / (f["arquivo"] + ".json")).unlink(missing_ok=True)
            al = alinhar_fala(pasta, carregar_projeto(pasta), n, perguntar=False)
            toks = al.get("tokens") or []
        # palavras do texto na ordem de frases_de: conta quantas vêm antes do trecho
        frases = frases_de(texto)
        corpo = " ".join(frases)
        inicio_no_corpo = corpo.find(" ".join(texto[ini_c:fim_c].split()))
        palavras = lambda s: len([p for p in s.split() if re.search(r"\w", p)])
        if TAG_RE.search(texto) and toks:   # emoções [x] não são faladas: conta as palavras sem elas
            antes, qtd = palavras(sem_tags(texto[:ini_c])), palavras(sem_tags(texto[ini_c:fim_c]))
            janela = toks[antes:antes + max(1, qtd)]
            if janela:
                a, b, exato = janela[0]["ini"], janela[-1]["fim"], True
        elif inicio_no_corpo >= 0 and toks:
            antes = len([p for p in corpo[:inicio_no_corpo].split() if re.search(r"\w", p)])
            qtd = len([p for p in " ".join(texto[ini_c:fim_c].split()).split() if re.search(r"\w", p)])
            janela = toks[antes:antes + max(1, qtd)]
            if janela:
                a, b, exato = janela[0]["ini"], janela[-1]["fim"], True
    except Exception as e:
        print("recorte sem o ouvido:", e, flush=True)
    if a is None:
        a, b = dur * ini_c / max(1, len(texto)), dur * fim_c / max(1, len(texto))
    a, b = max(0.0, a - 0.04), min(dur, b + 0.06)
    pasta_rec = pasta / "trechos"
    pasta_rec.mkdir(exist_ok=True)
    limpo = re.sub(r"[^\w ]", "", trecho)[:40].strip() or "trecho"
    saida = pasta_rec / f"{pathlib.Path(f['arquivo']).stem} - {limpo}.mp3"
    subprocess.run([str(FFMPEG), "-y", "-v", "error", "-i", str(arq), "-ss", f"{a:.3f}", "-to", f"{b:.3f}", "-af", "afade=t=in:d=0.005",
                    "-ac", "1", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "192k", str(saida)], check=True, creationflags=SEM_JANELA)
    return {"arquivo": str(saida), "nome": saida.name, "id": "saida:" + str(saida.relative_to(SAIDA)), "exato": exato, "dur": round(b - a, 2)}


# ---------------------------------------------------------------- 5 versões da frase selecionada (09/11/2026, pedido do Murilo)
# Seleciona um trecho na tela Corrigir → "Regravar · 5 versões": a(s) FRASE(S) inteira(s) que a seleção toca são gravadas 5x
# (o ElevenLabs v4 fala diferente a cada pedido), ele ouve cada uma e escolhe; a escolhida é emendada no lugar só daquela(s)
# frase(s), como no Regravar normal. As 5 ficam em <projeto>\_variacoes (pagas: nunca são apagadas).
VARIACOES = {"rodando": False, "feitas": 0, "total": 0, "itens": [], "erro": "", "gasto": 0, "parar": False, "plano": None}
TRAVA_VAR = threading.Lock()
MAX_VAR = 2500   # mesmo limite de um pedido (acima disso o v4 perde qualidade)


def tags_do_tom(tom):
    """"jeito de falar" digitado → marcações do ElevenLabs v3/v4 ("whispering, excited" → "[whispering] [excited] ").
    Elas mudam a entrega e não são faladas; contam como caracteres."""
    partes = [re.sub(r"[\[\]<>]", "", p).strip() for p in re.split(r"[,;\n]+", str(tom or ""))]
    partes = [p[:40] for p in partes if p][:4]
    return "".join(f"[{p}] " for p in partes)


def plano_variacoes(nome, n, ini_c, fim_c, qtd=1, tom="", o=None):
    """o que vai ser gravado e quanto custa, SEM gastar. 09/11: 1 versão por vez (pedido do Murilo; antes 5, depois 3).
    o = número da frase (menuzinho da frase verde); sem ele, vale a seleção ini_c..fim_c."""
    pasta = pasta_projeto(nome)
    f = carregar_projeto(pasta)["falas"][n]
    if not (pasta / f["arquivo"]).exists():
        raise RuntimeError("esta fala ainda não tem áudio")
    texto = f["texto"].strip()
    frases = frases_de(texto)
    if o is not None:
        if not 0 <= o < len(frases):
            raise RuntimeError("essa frase não existe mais no texto (aplique as mudanças e tente de novo)")
        tags = tags_do_tom(tom)
        tags = tags or tag_ativa(frases, o)   # sem "jeito de falar": mantém a emoção que já vale ali
        return {"n": n, "o1": o, "o2": o, "texto": frases[o], "tags": tags, "qtd": qtd, "chars": len(tags + frases[o]) * qtd}
    if fim_c <= ini_c or not f["texto"][max(0, ini_c):fim_c].strip():
        raise RuntimeError("selecione um trecho do texto")
    pos, spans = 0, []
    for fr in frases:
        k = texto.find(fr, pos)
        k = pos if k < 0 else k
        spans.append((k, k + len(fr)))
        pos = k + len(fr)
    # a tela manda a posição em f["texto"] (sem strip): acerta o deslocamento do começo
    desl = len(f["texto"]) - len(f["texto"].lstrip())
    a, b = ini_c - desl, fim_c - desl
    sel = [i for i, (x, y) in enumerate(spans) if x < b and y > a]
    if not sel:
        raise RuntimeError("selecione um trecho do texto")
    o1, o2 = sel[0], sel[-1]
    t = " ".join(frases[o1:o2 + 1])
    tags = tags_do_tom(tom) or (tag_ativa(frases, o1) if not TAG_RE.match(t) else "")
    if len(tags + t) > MAX_VAR:
        raise RuntimeError(f"trecho grande demais para regravar em versões ({len(t)} caracteres; até {MAX_VAR})")
    return {"n": n, "o1": o1, "o2": o2, "texto": t, "tags": tags, "qtd": qtd, "chars": len(tags + t) * qtd}


def gerar_variacoes(nome, pl):
    try:
        pasta = pasta_projeto(nome)
        pj = carregar_projeto(pasta)
        f = pj["falas"][pl["n"]]
        v = pj["vozes"].get(f["personagem"]) or {}
        idv = f.get("voz") or v.get("id")   # a MESMA voz do áudio que está lá (senão a emenda não combina)
        if not idv:
            raise RuntimeError("esta fala está sem voz escolhida")
        vid = clonar(idv, v.get("nome") or f["personagem"], lambda m: None)
        dest = pasta / "_variacoes"
        dest.mkdir(exist_ok=True)
        carimbo = time.strftime("%d%m-%H%M%S")
        base = len(VARIACOES["itens"])   # "gravar outra": a numeração continua da lista que já está na tela
        for j in range(pl["qtd"]):
            k = base + j
            if VARIACOES["parar"]:
                break
            # forceRegenerate: sem ele o HeyGen devolve do cache o MESMO áudio para o mesmo texto+voz (versões iguais)
            texto = pl.get("tags", "") + pl["texto"]
            arq = dest / f"{pl['n'] + 1:03d} frase {pl['o1'] + 1}-{pl['o2'] + 1} {carimbo} v{k + 1}.mp3"
            falar(texto, vid, arq, forcar=True)
            VARIACOES["gasto"] += len(texto)
            VARIACOES["itens"].append({"k": k + 1, "arquivo": arq.name, "id": "saida:" + str(arq.relative_to(SAIDA)),
                                       "dur": round(duracao(arq), 2)})
            VARIACOES["feitas"] = k + 1
    except Exception as e:  # noqa: BLE001
        VARIACOES["erro"] = str(e)
    finally:
        VARIACOES["rodando"] = False


def ajustar_alinhamento(pasta, f, al, o1, o2, dur_antes):
    """09/11/2026 (Murilo: "tem que ler tudo de novo?"): depois de trocar as frases o1..o2, atualiza a análise guardada em vez de
    o Whisper ouvir a fala inteira de novo. Antes de o1: igual. o1..o2: o trecho novo dividido pelo tamanho do texto (palavras
    por proporção). Depois de o2: tudo anda a diferença de duração. Qualquer problema = não grava (a tela analisa como antes)."""
    try:
        arq = pasta / f["arquivo"]
        dur = duracao(arq)
        delta = dur - dur_antes
        F = [dict(x) for x in al["frases"]]
        A, B = F[o1]["a"], F[o2]["b"]
        ini, fim = F[o1]["ini"] + 0.0, F[o2]["fim"] + delta   # as pausas das pontas (pre/pos) foram mantidas na emenda
        if fim <= ini or abs(delta) > dur_antes:
            return
        textos = frases_de(f["texto"].strip())
        tam = [max(1, len(textos[k]) if k < len(textos) else 1) for k in range(o1, o2 + 1)]
        tot, t = sum(tam), ini
        for j, k in enumerate(range(o1, o2 + 1)):
            d = (fim - ini) * tam[j] / tot
            F[k].update(ini=round(t, 3), fim=round(t + d, 3), a=round(A if j == 0 else t, 3), b=round(B + delta if k == o2 else t + d, 3))
            F[k].pop("incerta", None)
            t += d
        for k in range(o2 + 1, len(F)):
            for c in ("ini", "fim", "a", "b"):
                F[k][c] = round(F[k][c] + delta, 3)
        novo = {**al, "dur": round(dur, 3), "frases": F}
        palavras = [len([p for p in x.split() if re.search(r"\w", p)]) for x in textos]
        toks = al.get("tokens") or []
        if toks and len(palavras) == len(F) and sum(palavras) == len(toks):
            i0, i1 = sum(palavras[:o1]), sum(palavras[:o2 + 1])
            meio = []
            for k in range(o1, o2 + 1):
                q, a0, a1 = max(1, palavras[k]), F[k]["ini"], F[k]["fim"]
                meio += [{"ini": round(a0 + (a1 - a0) * w / q, 3), "fim": round(a0 + (a1 - a0) * (w + 0.9) / q, 3)} for w in range(palavras[k])]
            novo["tokens"] = toks[:i0] + meio + [{**x, "ini": round(x["ini"] + delta, 3), "fim": round(x["fim"] + delta, 3)} for x in toks[i1:]]
        else:
            novo.pop("tokens", None)   # sem as palavras certas: o "baixar trecho" analisa de novo só quando for usado
        _, chave, cache = chave_alinhamento(pasta, f)
        cache.parent.mkdir(exist_ok=True)
        novo["chave"] = chave
        cache.write_text(json.dumps(novo, ensure_ascii=False), encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        print("ajustar alinhamento:", e, flush=True)


def usar_variacao(nome, n, o1, o2, arquivo):
    """emenda a versão escolhida no lugar da(s) frase(s) o1..o2 da fala n; a anterior vai para 'versões antigas'"""
    pasta = pasta_projeto(nome)
    pj = carregar_projeto(pasta)
    f = pj["falas"][n]
    seg = pasta / "_variacoes" / pathlib.Path(arquivo).name
    if not seg.exists():
        raise RuntimeError("essa versão não está mais na pasta _variacoes")
    al = alinhar_fala(pasta, pj, n)
    if alinhamento_incerto(al, frases_de(f["texto"].strip()), [[o1, o2 + 1, o1, o2 + 1]]):
        raise RuntimeError("não achei essa frase no áudio com segurança. Use o Regravar normal (toque a frase e aperte M).")
    F = al["frases"]
    A, B = F[o1]["a"], F[o2]["b"]
    pre, pos = max(0.0, F[o1]["ini"] - A), max(0.0, B - F[o2]["fim"])
    arq = pasta / f["arquivo"]
    tmp = pasta / f"_emenda_var_{n}.mp3"
    dur_antes = duracao(arq)
    emendar(arq, A, B, seg, pre, pos, tmp)
    guardar_versao(pasta, pj, f, f["texto"].strip())   # o "↶ Desfazer" volta para a de antes
    trocar(tmp, arq)
    ajustar_alinhamento(pasta, f, al, o1, o2, dur_antes)
    salvar_projeto(pasta, pj)
    try:
        montar(pasta, pj["falas"], lambda m: None)
    except Exception as e:  # noqa: BLE001
        return {"ok": True, "aviso": f"A frase foi trocada, mas não consegui refazer o áudio completo/XML ({str(e)[:120]})."}
    return {"ok": True}


# ---------------------------------------------------------------- podcast (motor em podcast.py)
import podcast  # noqa: E402
podcast.configurar(sys.modules[__name__])


TRAVA_PODCAST = threading.Lock()


def rota_podcast(acao, corpo):
    pasta = pasta_projeto(corpo["projeto"])
    falas = carregar_projeto(pasta)["falas"]
    aviso = ""
    if acao == "ligar":
        e = podcast.ler(pasta)
        e["ligado"] = bool(corpo.get("ligado"))
        podcast.salvar(pasta, e)
    elif acao == "sugerir":   # não gasta voz: só o plano (Codex ou regra simples)
        _, aviso = podcast.sugerir(pasta, falas, corpo.get("quantidade") or "medio")
    elif acao == "salvar":
        e = podcast.ler(pasta)
        if "com_elementos" in corpo:
            e["com_elementos"] = bool(corpo["com_elementos"])
        if "elementos" in corpo:
            atuais = {x["id"]: x for x in e["elementos"]}
            novos = []
            for x in corpo["elementos"]:
                v = dict(atuais.get(x.get("id"), {}))
                texto = str(x.get("texto", v.get("texto", ""))).strip()[:40]
                if not texto:
                    continue
                if texto != v.get("texto") or x.get("quem", v.get("quem")) != v.get("quem"):
                    v["arquivo"] = ""   # texto ou pessoa mudou: precisa gerar de novo
                nova_fala = int(x.get("fala", v.get("fala", 0)))
                if nova_fala != v.get("fala"):
                    v["frase"] = None   # mudou de fala: a frase antiga não vale nela (e podia nem existir)
                v.update(texto=texto, quem=x.get("quem", v.get("quem")), fala=nova_fala, ativo=bool(x.get("ativo", True)))
                v.setdefault("id", ""); v.setdefault("frase", None); v.setdefault("borda", "fim"); v.setdefault("offset", 0.05)
                v.setdefault("ganho_db", -10.0); v.setdefault("arquivo", "")
                novos.append(v)
            usados = {x["id"] for x in novos if x["id"]}
            n = 1
            for x in novos:
                while not x["id"]:
                    if f"r{n}" not in usados:
                        x["id"] = f"r{n}"
                        usados.add(x["id"])
                    n += 1
            e["elementos"] = novos
        podcast.salvar(pasta, e)
    r = {}
    if acao != "salvar" and podcast.ler(pasta)["ligado"]:   # mudar a lista é instantâneo; o áudio vem depois, sem travar a tela
        with TRAVA_PODCAST:
            r = podcast.montar(pasta, falas)
    return {"podcast": podcast.estado_para_tela(pasta), "aviso": aviso, "avisos": r.get("avisos", []), "erro_montar": r.get("erro", "")}


def gerar_reacoes(nome):
    """gera as reações que faltam (gasta crédito: só pelo clique em Gerar, com confirmação na tela)"""
    def log(msg):
        TRABALHO["log"].append(time.strftime("%H:%M:%S ") + msg)
    TRABALHO.update(projeto=nome, agora="", montado=None)
    try:
        pasta = pasta_projeto(nome)
        TRABALHO["pasta"] = str(pasta)
        pj = carregar_projeto(pasta)
        feitos = podcast.gerar_elementos(pasta, pj, log)
        e = podcast.ler(pasta)
        e["ligado"] = True
        podcast.salvar(pasta, e)
        r = podcast.montar(pasta, pj["falas"])
        for a in r.get("avisos", []):
            log("Aviso: " + a)
        log(f"FIM: {feitos} elemento(s) gerado(s) · gasto real: {TRABALHO['gasto']} caracteres")
    except Exception as e:
        log(f"PAROU: {e}")
    finally:
        TRABALHO["rodando"] = False


# ---------------------------------------------------------------- servidor
class Servidor(ThreadingHTTPServer):
    """No Windows o servidor padrao do Python deixa DOIS programas usarem a mesma porta (SO_REUSEADDR) e o 'app ja
    aberto' nunca era detectado. Porta exclusiva: o segundo a tentar recebe erro."""
    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self):
        import socket
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def deve_sair(vivo, rodando, agora, timeout=None, grace=None):
    """Quando o servidor escondido deve se desligar. NUNCA com geracao rodando (ela e paga e tem que terminar)."""
    timeout = TIMEOUT_VIVO if timeout is None else timeout
    grace = GRACE_FECHAR if grace is None else grace
    if rodando:
        return False
    if not vivo["visto"]:                       # a janela nunca chegou a abrir
        return agora - vivo["inicio"] >= 120
    if vivo["fechando"] is not None and agora - vivo["fechando"] >= grace:
        return True                             # a janela avisou que fechou e ninguem voltou (recarregar volta em ~1 s)
    return agora - vivo["ultimo"] >= timeout    # sem sinal de vida (janela travou/PC dormiu)


def vigia():
    while True:
        time.sleep(1)
        if deve_sair(VIVO, TRABALHO["rodando"], time.time()):
            print("Janela fechada: desligando o servidor.", flush=True)
            ALINHADOR.fechar()
            os._exit(0)


# ---------------------------------------------------------------- atualiza sozinho (regra do Murilo de 22/11/2026)
# "eu prefiro que atualize sozinho em aplicativos como esse": o servidor vigia o próprio código; mudou, parou de mudar,
# compila e não tem nada rodando -> sobe um servidor novo (--reinicio, sem abrir outra janela) e este sai. A tela vê a
# versão nova pelo /api/vivo e recarrega quando está parada (ou mostra a faixa "versão nova"). Modelo: Edição Automatica.
OCUPADO_EXTRA = {"n": 0}   # janela de "salvar XML" aberta etc.: não reinicia debaixo dela


def _arquivos_codigo():
    fs = list(APP.glob("*.py")) + [APP / "index.html"]
    for nome in ("heygen", "eleven", "lipsync", "login_cifrado"):   # assets do Duck que o app importa
        m = sys.modules.get(nome)
        if m and getattr(m, "__file__", None):
            fs.append(pathlib.Path(m.__file__))
    return [f for f in fs if f.is_file()]


def _assinatura(arquivos):
    out = {}
    for f in arquivos:
        try:
            out[str(f)] = f.stat().st_mtime_ns
        except OSError:
            pass
    return out


def _versao_tela():
    try:
        return str((APP / "index.html").stat().st_mtime_ns)
    except OSError:
        return ""


VERSAO = {"tela": _versao_tela()}


def _ocupado():
    return bool(TRABALHO["rodando"] or VARIACOES["rodando"] or OCUPADO_EXTRA["n"] > 0)


def reinicia_sozinho():
    base = _assinatura(_arquivos_codigo())
    while True:
        time.sleep(2)
        try:
            VERSAO["tela"] = _versao_tela()
            atual = _assinatura(_arquivos_codigo())
            if atual == base:
                continue
            time.sleep(3)                                     # espera o arquivo parar de mudar (escrita em andamento)
            if _assinatura(_arquivos_codigo()) != atual or _ocupado():
                continue
            # só conta arquivo que JÁ era vigiado e mudou. Arquivo que "aparece" (ex.: eleven.py, que só é importado
            # quando a tela pede as contas) não é código novo: antes isso reiniciava o app à toa logo depois de abrir e
            # derrubava a análise do karaokê no meio ("o analisador fechou", 25/11/2026)
            mudou = [pathlib.Path(k) for k in atual if k in base and atual[k] != base[k]]
            if not mudou:
                base = atual
                continue
            if not any(f.suffix == ".py" for f in mudou):
                base = atual                                  # só a tela mudou: ela mesma se recarrega pelo /api/vivo
                continue
            erro = None
            for f in mudou:
                if f.suffix == ".py":
                    try:
                        compile(f.read_bytes(), str(f), "exec")   # só confere a sintaxe
                    except Exception as e:  # noqa: BLE001
                        erro = f"{f.name}: {e}"
            if erro:
                print("atualização sozinha adiada (código novo não compila):", erro, flush=True)
                base = atual
                continue
            print("atualização sozinha: código novo, reiniciando", [f.name for f in mudou], flush=True)
            ALINHADOR.fechar()
            subprocess.Popen([sys.executable] + [a for a in sys.argv if a != "--reinicio"] + ["--reinicio"],
                             creationflags=SEM_JANELA, cwd=str(APP))
            time.sleep(.3)
            os._exit(0)
        except Exception as e:  # noqa: BLE001
            print("vigia de atualização:", e, flush=True)


def abrir_janela(url):
    """Janela propria (sem barra de endereco/abas), como um app. Edge; senao Chrome; senao o navegador padrao.
    03/11/2026: TODOS os programas do Duck dividem UM Edge só (pasta DuckJanela), sem extensões nem downloads do Edge"""
    candidatos = [os.path.join(os.environ.get(v, ""), *p) for v, p in (
        ("PROGRAMFILES(X86)", ("Microsoft", "Edge", "Application", "msedge.exe")),
        ("PROGRAMFILES", ("Microsoft", "Edge", "Application", "msedge.exe")),
        ("PROGRAMFILES", ("Google", "Chrome", "Application", "chrome.exe")),
        ("PROGRAMFILES(X86)", ("Google", "Chrome", "Application", "chrome.exe")),
        ("LOCALAPPDATA", ("Google", "Chrome", "Application", "chrome.exe")))]
    perfil = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "DuckJanela")
    os.makedirs(perfil, exist_ok=True)
    for exe in candidatos:
        if os.path.isfile(exe):
            subprocess.Popen([exe, f"--app={url}", f"--user-data-dir={perfil}", "--window-size=1320,900",
                              "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-component-update", "--autoplay-policy=no-user-gesture-required"])
            return
    webbrowser.open(url)


class Tela(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def responder(self, dados, tipo="application/json", codigo=200):
        corpo = dados if isinstance(dados, bytes) else json.dumps(dados, ensure_ascii=False).encode()
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        if tipo.startswith("text/html"):   # só o próprio PC (o Montador) pode mostrar esta tela numa moldura: site de fora não
            self.send_header("Content-Security-Policy", "frame-ancestors 'self' http://127.0.0.1:* http://localhost:*")
            self.send_header("Cache-Control", "no-store")   # 09/11/2026: a janela mostrava a tela velha depois de atualizar
        self.end_headers()
        self.wfile.write(corpo)

    def _host_ok(self):
        """só atende quem chama pelo endereço do próprio app: um site que se disfarce de 127.0.0.1 (DNS rebinding)
        chega com outro nome no Host e é recusado"""
        if self.headers.get("Host", "") in (f"127.0.0.1:{PORTA}", f"localhost:{PORTA}"):
            return True
        self.responder({"erro": "pedido recusado"}, codigo=403)
        return False

    def do_GET(self):
        if not self._host_ok():
            return
        url = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(url.query)
        try:
            if url.path == "/":
                self.responder((APP / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/api/biblioteca":
                raiz, c = biblioteca(), config()
                todas = carregar_biblioteca(todas_as_pastas=True) if raiz else []
                ligadas = set(pastas_biblioteca(raiz)) if (raiz and c["pastas"] is None and not INSTALADO) else set(c["pastas"] or [])
                self.responder({"vozes": [v for v in todas if v["pasta"] in ligadas]
                                         + [v for v in carregar_biblioteca() if not v["id"].startswith("lib:")],
                                "tem_chave": bool(chave()), "pool": ler_json(POOL_ARQ, None), "ffmpeg": bool(FFMPEG),
                                "biblioteca": {"pasta": str(raiz) if raiz else "", "escolheu": c["pastas"] is not None or not INSTALADO,
                                               "pastas": [{"nome": n, "ligada": n in ligadas,
                                                           "qtd": sum(1 for v in todas if v["pasta"] == n),
                                                           "novas": sum(1 for v in todas if v["pasta"] == n and v.get("nova"))}
                                                          for n in pastas_biblioteca(raiz)] if raiz else []}})
            elif url.path == "/api/heygen":
                self.responder({"vozes": vozes_heygen_rapido() if chave() else []})
            elif url.path == "/api/projetos":
                self.responder({"projetos": listar_projetos()})
            elif url.path == "/api/projeto":
                self.responder(detalhar_projeto(q["nome"][0]))
            elif url.path == "/foto":   # foto do avatar de uma voz (só imagem, só de dentro das pastas de vozes)
                a = caminho_audio(q["id"][0])
                f = foto_de(a) if a else None
                if not f:
                    return self.responder({"erro": "sem foto"}, codigo=404)
                tipo = {".png": "image/png", ".webp": "image/webp"}.get(f.suffix.lower(), "image/jpeg")
                self.responder(f.read_bytes(), tipo)
            elif url.path == "/gerador.ico":
                self.responder((APP / "gerador.ico").read_bytes(), "image/x-icon")
            elif url.path == "/api/vivo":     # sinal de vida da janela (a cada 10 s) + versão da tela (atualiza sozinho)
                VIVO.update(ultimo=time.time(), fechando=None, visto=True)
                JANELAS[q.get("j", [""])[0]] = time.time()
                self.responder({"ok": True, "tela": VERSAO["tela"], "ocupado": _ocupado()})
            elif url.path == "/api/motor":    # contas (HeyGen + ElevenLabs do Manager), créditos e modelos
                contas, modelos = info_contas(forcar="atualizar" in q)
                m = motor()
                self.responder({"contas": contas, "atual": {"conta": m["conta"], "modelo": m["modelo"], "tipo": m["tipo"], "tags": modelo_entende_tags(m)},
                                "modelos": {"heygen": MODELOS_HEYGEN, "eleven": modelos}})
            elif url.path == "/api/progresso":
                self.responder({**TRABALHO, "preparando": PREPARANDO})
            elif url.path == "/audio":
                p = caminho_audio(q["id"][0])
                if not p or not p.is_file():
                    return self.responder({"erro": "áudio não encontrado"}, codigo=404)
                tam = p.stat().st_size
                tipo = "audio/wav" if p.suffix.lower() == ".wav" else "audio/mpeg"
                m = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", "").strip())
                if not m or not (m.group(1) or m.group(2)):
                    ini, fim, codigo = 0, tam - 1, 200
                else:
                    # pedido por pedaco: deixa o player pular para qualquer ponto do audio ("-500" = os últimos 500 bytes)
                    if m.group(1):
                        ini, fim = int(m.group(1)), min(int(m.group(2)) if m.group(2) else tam - 1, tam - 1)
                    else:
                        ini, fim = max(0, tam - int(m.group(2))), tam - 1
                    if ini >= tam or ini > fim:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{tam}")
                        self.end_headers()
                        return
                    codigo = 206
                self.send_response(codigo)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Type", tipo)
                if q.get("baixar"):
                    # 09/11/2026: a tela pode pedir outro nome ("001 - X v3.mp3", 1 nome por versão); só nome simples, mesma extensão
                    nome_b = re.sub(r'[\\/:*?"<>|]+', "", (q.get("nome") or [""])[0]).strip()
                    if not nome_b or pathlib.Path(nome_b).suffix.lower() != p.suffix.lower():
                        nome_b = p.name
                    self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + urllib.parse.quote(nome_b))
                if codigo == 206:
                    self.send_header("Content-Range", f"bytes {ini}-{fim}/{tam}")
                self.send_header("Content-Length", str(fim - ini + 1))
                self.end_headers()
                with open(p, "rb") as arq:   # lê só o pedaço pedido (o roteiro completo é grande)
                    arq.seek(ini)
                    falta = fim - ini + 1
                    while falta > 0:
                        bloco = arq.read(min(1 << 20, falta))
                        if not bloco:
                            break
                        self.wfile.write(bloco)
                        falta -= len(bloco)
            else:
                self.responder({"erro": "?"}, codigo=404)
        except Exception as e:
            self.responder({"erro": str(e)}, codigo=500)

    def do_POST(self):
        if not self._host_ok():
            return
        try:
            corpo = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        except ValueError:
            corpo = {}   # sendBeacon do "fechando" manda corpo vazio/texto
        try:
            if self.path.split("?")[0] == "/api/fechando":   # a janela avisou que esta fechando (recarregar cancela: volta a mandar sinal)
                if self.headers.get("Origin") not in (None, f"http://127.0.0.1:{PORTA}", f"http://localhost:{PORTA}"):
                    return self.responder({"erro": "pedido recusado"}, codigo=403)
                jid = urllib.parse.parse_qs(self.path.partition("?")[2]).get("j", [""])[0]
                JANELAS.pop(jid, None)
                if not outra_janela_viva(jid):   # só desliga se NENHUMA outra janela estiver aberta
                    VIVO["fechando"] = time.time()
                return self.responder({"ok": True})
            # só a tela do app manda JSON; um site qualquer aberto no Chrome não consegue (o navegador bloqueia), então
            # ninguém de fora dispara geração paga
            if "application/json" not in self.headers.get("Content-Type", "") or \
                    self.headers.get("Origin", f"http://127.0.0.1:{PORTA}") not in (f"http://127.0.0.1:{PORTA}", f"http://localhost:{PORTA}"):
                return self.responder({"erro": "pedido recusado"}, codigo=403)
            if self.path == "/api/estimar":
                return self.responder(estimar(corpo["projeto"], corpo))
            if self.path == "/api/alinhar":
                pasta = pasta_projeto(corpo["projeto"])
                return self.responder(alinhar_fala(pasta, carregar_projeto(pasta), int(corpo["n"])))
            if self.path in ("/api/regravar", "/api/gerar", "/api/podcast/gerar"):
                if motor()["tipo"] == "heygen":   # ElevenLabs direto não precisa do HeyGen conectado
                    if not chave():
                        return self.responder({"erro": HG.CONECTE}, codigo=400)
                    hgc = info_contas(forcar=True)[0][0]   # confere de verdade: a conexão pode ter vencido (27/11/2026)
                    if hgc.get("erro"):
                        return self.responder({"erro": "o HeyGen está desconectado (" + hgc["erro"][:160] + "). Reconecte no "
                                               "Duck Manager › Conexões › HeyGen, ou escolha ElevenLabs 1 ou 2. Nada foi gasto."}, codigo=400)
                if not FFMPEG:   # sem ffmpeg o áudio seria pago e depois não daria para juntar/cortar
                    return self.responder({"erro": "falta o ffmpeg neste PC: instale o Duck Chrome Downloader pelo Duck Manager e reabra o Gerador"}, codigo=400)
                with TRAVA_TRABALHO:   # confere E marca de uma vez: dois cliques rápidos nunca pagam duas vezes
                    if TRABALHO["rodando"] or VARIACOES["rodando"]:
                        return self.responder({"erro": "já tem uma geração rodando"}, codigo=409)
                    TRABALHO.update(rodando=True, log=[], feitas=0, total=0, gasto=0, parar=False, arquivos=[],
                                    tipo={"/api/regravar": "corrigir", "/api/gerar": "gerar"}.get(self.path, "elementos"), inicio=time.time())
                if self.path == "/api/podcast/gerar":
                    alvo, args = gerar_reacoes, (corpo["projeto"],)
                elif self.path == "/api/regravar":
                    alvo, args = regravar, (corpo["projeto"], corpo.get("pedidos") or [], corpo.get("vozes") or {})
                else:
                    alvo, args = gerar, (corpo.get("titulo", ""), corpo["falas"], corpo["mapa"])
                try:
                    threading.Thread(target=alvo, args=args, daemon=True).start()
                except Exception:
                    TRABALHO["rodando"] = False
                    raise
                return self.responder({"ok": True})
            if self.path == "/api/voltar":
                if TRABALHO["rodando"]:
                    return self.responder({"erro": "espere a geração terminar"}, codigo=409)
                return self.responder(voltar_versao(corpo["projeto"], int(corpo["n"])))
            if self.path == "/api/preparar":
                if PREPARANDO["projeto"] != corpo["projeto"] or PREPARANDO["feitas"] >= PREPARANDO["total"]:
                    threading.Thread(target=preparar_projeto, args=(corpo["projeto"],), daemon=True).start()
                return self.responder({"ok": True})
            if self.path in ("/api/podcast/ligar", "/api/podcast/sugerir", "/api/podcast/salvar", "/api/podcast/montar"):
                if TRABALHO["rodando"]:
                    return self.responder({"erro": "espere o trabalho em andamento terminar"}, codigo=409)
                return self.responder(rota_podcast(self.path.rsplit("/", 1)[1], corpo))
            if self.path == "/api/custo_gerar":
                return self.responder(custo_gerar(corpo.get("titulo", ""), corpo.get("falas") or [], corpo.get("mapa") or {}))
            if self.path == "/api/recortar":
                return self.responder(recortar(corpo["projeto"], int(corpo["n"]), int(corpo["ini"]), int(corpo["fim"])))
            def plano_do_pedido():
                o = corpo.get("o")
                return plano_variacoes(corpo["projeto"], int(corpo["n"]), int(corpo.get("ini") or 0), int(corpo.get("fim") or 0),
                                       tom=corpo.get("tom", ""), o=None if o is None else int(o))
            if self.path == "/api/variacoes/plano":
                return self.responder(plano_do_pedido())
            if self.path == "/api/variacoes/estado":
                return self.responder({k: v for k, v in VARIACOES.items()})
            if self.path == "/api/variacoes/parar":
                VARIACOES["parar"] = True
                return self.responder({"ok": True})
            if self.path == "/api/variacoes/gerar":
                if not chave():
                    return self.responder({"erro": HG.CONECTE}, codigo=400)
                pl = plano_do_pedido()
                with TRAVA_VAR:   # confere E marca de uma vez: clique duplo não paga 2x
                    if VARIACOES["rodando"] or TRABALHO["rodando"]:
                        return self.responder({"erro": "espere a gravação em andamento terminar"}, codigo=409)
                    ant = VARIACOES.get("plano") or {}
                    mesma = corpo.get("continuar") and (ant.get("projeto"), ant.get("n"), ant.get("o1"), ant.get("o2")) == \
                        (corpo["projeto"], pl["n"], pl["o1"], pl["o2"])
                    itens, gasto = (VARIACOES["itens"], VARIACOES["gasto"]) if mesma else ([], 0)   # outra versão da MESMA frase: soma
                    VARIACOES.update(rodando=True, feitas=len(itens), total=len(itens) + pl["qtd"], itens=itens, erro="",
                                     gasto=gasto, parar=False, plano={**pl, "projeto": corpo["projeto"]})
                threading.Thread(target=gerar_variacoes, args=(corpo["projeto"], pl), daemon=True).start()
                return self.responder({"ok": True, **pl})
            if self.path == "/api/variacoes/usar":
                if VARIACOES["rodando"] or TRABALHO["rodando"]:
                    return self.responder({"erro": "espere a gravação em andamento terminar"}, codigo=409)
                return self.responder(usar_variacao(corpo["projeto"], int(corpo["n"]), int(corpo["o1"]), int(corpo["o2"]),
                                                    corpo["arquivo"]))
            if self.path == "/api/parar":
                TRABALHO["parar"] = True
                return self.responder({"ok": True})
            if self.path == "/api/ler":
                self.responder({"falas": ler_roteiro(corpo["texto"])})
            elif self.path == "/api/sugerir":
                self.responder({"sugestoes": sugerir_com_historico(corpo["personagens"], corpo.get("pool"),
                                                                   corpo.get("fixos"))})
            elif self.path == "/api/motor":   # escolher conta/modelo (não troca no meio de uma geração)
                if TRABALHO.get("rodando"):
                    return self.responder({"erro": "espere a geração terminar para trocar de conta ou modelo"}, codigo=409)
                c = config()
                conta = str(corpo.get("conta") or "heygen")
                if conta != "heygen" and not any("eleven:" + impressao(k) == conta for k in chaves_eleven()):
                    return self.responder({"erro": "essa conta do ElevenLabs não está mais no Duck Manager"}, codigo=400)
                if conta != c.get("motor_conta"):
                    c["motor_modelo"] = ""   # outra conta = modelo padrão dela, a não ser que venha junto
                c["motor_conta"] = conta
                if corpo.get("modelo"):
                    c["motor_modelo"] = str(corpo["modelo"])
                salvar_config(c)
                m = motor()
                self.responder({"conta": m["conta"], "modelo": m["modelo"], "tipo": m["tipo"], "tags": modelo_entende_tags(m)})
            elif self.path == "/api/pool":
                POOL_ARQ.write_text(json.dumps(corpo.get("pool")), encoding="utf-8")
                self.responder({"ok": True})
            elif self.path == "/api/biblioteca_config":   # pastas escolhidas / outra pasta de biblioteca
                c = config()
                if "pastas" in corpo:
                    c["pastas"] = [str(x) for x in (corpo["pastas"] or [])]
                if "pasta" in corpo:
                    p = pathlib.Path(corpo["pasta"] or "")
                    if corpo["pasta"] and not p.is_dir():
                        return self.responder({"erro": "essa pasta não existe"}, codigo=400)
                    # tem que parecer uma biblioteca (áudios em subpastas): escolher "C:\" faria o app varrer o disco todo
                    def parece_biblioteca(raiz):
                        if (raiz / "LEIA-ME.txt").exists() and (raiz / EQUIPE).is_dir():
                            return True
                        try:   # ou: subpastas com áudio + a ficha (.json) ao lado, como a biblioteca da equipe
                            return any(sub.is_dir() and any(sub.glob("*.mp3.json")) for sub in raiz.iterdir())
                        except OSError:
                            return False
                    if corpo["pasta"] and not parece_biblioteca(p):
                        return self.responder({"erro": "essa pasta não parece a biblioteca de vozes (escolha a pasta \"Vozes D1\", que tem as pastas com os áudios)"}, codigo=400)
                    c["biblioteca"] = str(p) if corpo["pasta"] else ""
                    _BIB_CACHE["t"] = 0
                salvar_config(c)
                self.responder({"ok": True})
            elif self.path == "/api/aceitar":   # passou a usar uma voz que outro editor colocou na biblioteca
                c = config()
                if corpo.get("id") and corpo["id"] not in c["aceitas"]:
                    c["aceitas"].append(corpo["id"])
                    salvar_config(c)
                self.responder({"ok": True})
            elif self.path == "/api/ler_arquivo":
                self.responder({"texto": texto_do_arquivo(corpo["nome"], base64.b64decode(corpo["dados"]))})
            elif self.path == "/api/anexar":
                nome = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", corpo["nome"]).strip(" .") or "voz.mp3"
                ext_in = pathlib.Path(nome).suffix.lower()
                if ext_in not in AUDIO_EXT + CONVERTE_EXT:   # na pasta da equipe só entra áudio
                    return self.responder({"erro": "use um áudio (.mp3, .wav, .m4a, .flac, .ogg...) ou um vídeo (.mp4, .mov...)"}, codigo=400)
                dados = base64.b64decode(corpo["dados"])
                if ext_in in CONVERTE_EXT:
                    if len(dados) > 300 * 1024 * 1024:
                        return self.responder({"erro": "arquivo grande demais (máximo 300 MB): corte um trecho de até 3 minutos de fala"}, codigo=400)
                    try:
                        dados = so_o_audio(dados, ext_in)   # vídeo/outro formato -> .mp3 (só o som)
                    except RuntimeError as e:
                        return self.responder({"erro": str(e)}, codigo=400)
                    ext_in = ".mp3"
                nome = pathlib.Path(nome).stem[:100].strip(" .") + ext_in
                if len(dados) > 50 * 1024 * 1024:
                    return self.responder({"erro": "áudio grande demais (máximo 50 MB; 3 minutos de fala bastam)"}, codigo=400)
                img = None
                if corpo.get("foto"):   # foto opcional do avatar: confere antes de gravar qualquer coisa
                    ext = "." + str(corpo.get("foto_ext") or "jpg").lower().strip(".")
                    ext = ".jpg" if ext == ".jpeg" else ext
                    img = base64.b64decode(corpo["foto"])
                    if ext not in FOTO_EXT or len(img) > 10 * 1024 * 1024:
                        return self.responder({"erro": "a foto tem que ser .jpg, .png ou .webp, até 10 MB"}, codigo=400)
                raiz = biblioteca()
                # com a biblioteca da equipe no PC: a voz nova vai para "Vozes da equipe" (os outros editores veem e
                # escolhem se usam); sem ela, fica só neste PC
                destino = raiz / EQUIPE if (raiz and not corpo.get("pessoal")) else ANEXOS
                destino.mkdir(parents=True, exist_ok=True)
                p, k = destino / nome, 2
                # mesmo nome com OUTRO áudio (ex.: dois "audio.mp3" do WhatsApp): vira "audio (2).mp3". Sobrescrever
                # faria a geração usar o clone do áudio antigo
                while p.exists() and p.read_bytes() != dados:
                    p, k = destino / f"{pathlib.Path(nome).stem} ({k}){pathlib.Path(nome).suffix}", k + 1
                p.write_bytes(dados)
                if img is not None:
                    for velha in FOTO_EXT:
                        p.with_name(p.name + velha).unlink(missing_ok=True)
                    p.with_name(p.name + ext).write_bytes(img)
                if destino == ANEXOS:
                    if corpo.get("descricao"):
                        p.with_name(p.name + ".json").write_text(json.dumps({"descricao": corpo["descricao"]}, ensure_ascii=False), encoding="utf-8")
                    return self.responder({"id": "anexo:" + p.name, "nome": p.stem, "equipe": False})
                ficha = p.with_name(p.name + ".json")
                if not ficha.exists():
                    ficha.write_text(json.dumps({
                        "nome": p.stem, "quem": corpo.get("quem", ""), "descricao": corpo.get("descricao", "") or "Voz anexada por " + nome_usuario(),
                        "medido": "", "genero": corpo.get("genero", "?"), "duracao": 0, "estudio": True,
                        "adicionado_por": nome_usuario(), "adicionado_por_usuario": os.environ.get("USERNAME", ""),
                        "adicionado_em": time.strftime("%Y-%m-%d"), "revisado_em": "", "origem": "anexada"},
                        ensure_ascii=False, indent=1), encoding="utf-8")
                vid = "lib:" + str(p.relative_to(raiz))
                c = config()
                if c["pastas"] is None and INSTALADO:
                    c["pastas"] = [EQUIPE]
                if c["pastas"] is not None and EQUIPE not in c["pastas"]:
                    c["pastas"].append(EQUIPE)   # quem anexou passa a ver a pasta da equipe
                if vid not in c["aceitas"]:
                    c["aceitas"].append(vid)
                salvar_config(c)
                self.responder({"id": vid, "nome": p.stem, "equipe": True})
            elif self.path == "/api/salvar_xml":
                origem = pathlib.Path(corpo.get("xml") or "").resolve()
                if not (origem.is_file() and origem.suffix.lower() == ".xml" and SAIDA.resolve() in origem.parents):
                    raise RuntimeError("ainda não tem XML deste projeto: gere as falas primeiro")
                if TRABALHO.get("rodando"):
                    raise RuntimeError("espere a geração terminar: o XML ainda está sendo refeito")
                c = config()
                inicial = c.get("xml_destino") or str(pathlib.Path.home() / "Desktop")
                OCUPADO_EXTRA["n"] += 1   # janela aberta + cópia: o app não se reinicia no meio
                try:
                    destino = escolher_pasta("Onde salvar o XML? (vai o XML + a pasta \"Arquivos - ...\" com os áudios)", inicial)
                    novo = exportar_xml(origem, destino) if destino else None
                finally:
                    OCUPADO_EXTRA["n"] -= 1
                if not destino:
                    self.responder({"ok": True, "cancelou": True})
                    return
                c = config(); c["xml_destino"] = destino; salvar_config(c)
                antes = janelas_explorer()
                subprocess.Popen(["explorer", "/select,", str(novo)])
                threading.Thread(target=trazer_explorer, args=(antes, novo.parent.name), daemon=True).start()
                self.responder({"ok": True, "xml": str(novo), "arquivos": str(novo.parent / ("Arquivos - " + novo.stem))})
            elif self.path == "/api/abrir":
                alvo = corpo.get("arquivo")
                p = pathlib.Path(alvo).resolve() if alvo else None
                pasta = pathlib.Path(corpo["pasta"]).resolve() if corpo.get("pasta") else None
                antes = janelas_explorer()
                if p and p.exists() and SAIDA.resolve() in p.parents:
                    subprocess.Popen(["explorer", "/select,", str(p)])   # abre a pasta com o arquivo marcado
                    alvo_nome = p.parent.name
                # explorer.exe direto (e não os.startfile): o startfile abria a pasta ATRÁS da janela do app e parecia
                # que o botão não fazia nada
                elif pasta and pasta.is_dir() and SAIDA.resolve() in pasta.parents:
                    subprocess.Popen(["explorer", str(pasta)])
                    alvo_nome = pasta.name
                else:
                    destino = pathlib.Path(TRABALHO["pasta"] or SAIDA)
                    subprocess.Popen(["explorer", str(destino)])
                    alvo_nome = destino.name
                threading.Thread(target=trazer_explorer, args=(antes, alvo_nome), daemon=True).start()
                self.responder({"ok": True})
            else:
                self.responder({"erro": "?"}, codigo=404)
        except Exception as e:
            self.responder({"erro": str(e)}, codigo=500)


if __name__ == "__main__":
    SAIDA.mkdir(exist_ok=True)
    url_app = f"http://127.0.0.1:{PORTA}"
    reinicio = "--reinicio" in sys.argv   # subiu sozinho depois de uma atualização: a janela já está aberta
    servidor = None
    for _ in range(60 if reinicio else 1):   # no reinício o servidor velho ainda está saindo: espera a porta liberar
        try:
            servidor = Servidor(("127.0.0.1", PORTA), Tela)
            break
        except OSError:
            time.sleep(.3)
    if servidor is None:
        # porta ocupada = o app ja esta aberto (clicou 2x no abrir): so traz uma janela para ele, sem segundo servidor
        print("O app já estava aberto: abrindo uma janela para ele.", flush=True)
        if "--sem-navegador" not in sys.argv and not reinicio:
            abrir_janela(url_app)
        sys.exit(0)
    print(f"Gerador de Vozes D1 aberto em {url_app}" + (" (atualizado sozinho)" if reinicio else ""), flush=True)
    if reinicio:
        VIVO.update(ultimo=time.time(), visto=True)          # a janela já existe: não conta os 2 min de "ninguém abriu"
        sys.argv = [a for a in sys.argv if a != "--sem-navegador"] + ["--sem-navegador"]
    if "--sem-atualizar" not in sys.argv:
        threading.Thread(target=reinicia_sozinho, daemon=True).start()
    threading.Thread(target=aquecer, daemon=True).start()
    if SAI_AO_FECHAR:
        threading.Thread(target=vigia, daemon=True).start()
    if "--sem-navegador" not in sys.argv:
        abrir_janela(url_app)
    servidor.serve_forever()
