# Logins guardados CIFRADOS pelo Windows (20/10/2026, pedido do Murilo): HeyGen, Higgsfield e Magnific.
# DPAPI do usuário atual (só esta conta do Windows, neste PC, abre), entropia "duck-conexao" — a mesma do Duck Manager
# (classe LoginCifrado no gerenciador\DuckManager.cs). Quem usa: assets\heygen.py, assets\lipsync.py, aistudio\magnific.py,
# aistudio\motor.py.
# Formatos:
#   - heygen-mcp.dat: os bytes cifrados direto (dentro, o JSON do login).
#   - higgsfield.json / magnific.json: {"formato": "duck-dpapi-1", "conectado": true, "dados": "<base64 cifrado>"}.
#     Continua .json com "conectado": true porque o Duck no Premiere (tools\lipsync.js, tools\wan-lipsync.js) só confere
#     se o arquivo diz que está conectado (o UXP não sabe decifrar).
#   - o ANTIGO (texto puro, de antes de 20/10): é lido normalmente e regravado cifrado na 1ª leitura, sem precisar
#     conectar de novo. Antes de regravar, cópia de segurança em <arquivo>.bak, apagada assim que o cifrado é conferido
#     (revisão de segurança 20/10: antes ficava 1 dia em texto puro).
#     "Desconectar" no Manager apaga o login e a cópia.
import base64
import json
import os
import shutil
import time
import uuid

FORMATO = "duck-dpapi-1"
ENTROPIA = b"duck-conexao"


def _dpapi(dados, cifrar):
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def blob(b):
        buf = ctypes.create_string_buffer(b, len(b))
        return BLOB(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    ent, _b1 = blob(dados)
    ext, _b2 = blob(ENTROPIA)
    saida = BLOB()
    fn = ctypes.windll.crypt32.CryptProtectData if cifrar else ctypes.windll.crypt32.CryptUnprotectData
    # 0x1 = CRYPTPROTECT_UI_FORBIDDEN (nunca abre janela)
    if not fn(ctypes.byref(ent), None, ctypes.byref(ext), None, None, 0x1, ctypes.byref(saida)):
        return None
    try:
        return ctypes.string_at(saida.pbData, saida.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(saida.pbData)


def cifrar(b):
    r = _dpapi(b, True)
    if r is None:
        raise RuntimeError("o Windows não conseguiu cifrar o login")
    return r


def decifrar(b):
    return _dpapi(b, False)


# revisão antes de publicar (20/10): só cifra o higgsfield.json/magnific.json depois que o Duck Manager viu o Duck >= 2.20.27
# e o Right Click >= 1.0.14 neste PC (ele cria este arquivo-sinal). Antes disso um Duck/AI Studio antigo não leria o cifrado.
def pode_cifrar():
    return os.path.exists(os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "Duck", "logins-cifrados.ok"))


class TravaEntreProgramas:
    """14/12/2026 (ele: "tá caindo todo dia"): uma renovação de login por vez, entre programas. O Higgsfield troca o refresh_token
    a cada renovação e CANCELA o login inteiro se o antigo for usado de novo (a janela Imagem lia saldo + catálogo + custo juntos).
    Mesmo arquivo <login>.lock do Duck Manager (ValidarLogin) e do aistudio\\magnific.py: esquecido há mais de 60 s sai; sem
    conseguir em ~35 s (a renovação leva até 30 s), segue sem ela."""

    def __init__(self, arq, espera=35.0):
        self.trava, self.fd, self.espera = arq + ".lock", None, espera

    def __enter__(self):
        fim = time.time() + self.espera
        while time.time() < fim:
            try:
                self.fd = os.open(self.trava, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                return self
            except (FileExistsError, PermissionError):
                try:
                    if time.time() - os.path.getmtime(self.trava) > 60:
                        os.remove(self.trava)
                        continue
                except OSError:
                    pass
                time.sleep(0.1)
            except OSError:
                break
        return self

    def __exit__(self, *a):
        if self.fd is not None:
            os.close(self.fd)
            try:
                os.remove(self.trava)
            except OSError:
                pass


def _cru(arq):
    """.dat = bytes cifrados direto; o resto (.json) = envelope JSON"""
    return arq.lower().endswith(".dat")


def _abrir(bruto, arq):
    """bytes do arquivo → (login, era_texto_puro)"""
    txt = bruto.lstrip(b"\xef\xbb\xbf").strip()
    if txt.startswith(b"{"):
        d = json.loads(txt.decode("utf-8"))
        if isinstance(d, dict) and d.get("formato") == FORMATO:
            claro = decifrar(base64.b64decode(d.get("dados") or ""))
            return (json.loads(claro.decode("utf-8")) if claro else None), False
        return (d if isinstance(d, dict) else None), True
    claro = decifrar(bruto)
    return (json.loads(claro.decode("utf-8")) if claro else None), False


def gravar(arq, login):
    os.makedirs(os.path.dirname(arq) or ".", exist_ok=True)
    if os.name != "nt":   # Mac: não existe o cofre do Windows; fica como era (texto, só na pasta do usuário)
        with open(arq, "w", encoding="utf-8") as f:
            json.dump(login, f)
        try:
            os.chmod(arq, 0o600)   # só o próprio usuário lê
        except OSError:
            pass
        return
    if not _cru(arq) and not pode_cifrar():   # ainda tem peça antiga neste PC: texto, como antes
        tmp = f"{arq}.{uuid.uuid4().hex[:8]}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(login, f)
        _trocar(tmp, arq)
        return
    seg = cifrar(json.dumps(login).encode("utf-8"))
    if _cru(arq):
        dados = seg
    else:
        dados = json.dumps({"formato": FORMATO, "conectado": True, "dados": base64.b64encode(seg).decode("ascii")}).encode("utf-8")
    tmp = f"{arq}.{uuid.uuid4().hex[:8]}.tmp"   # nome único: duas renovações ao mesmo tempo não brigam pelo .tmp
    with open(tmp, "wb") as f:
        f.write(dados)
    _trocar(tmp, arq)


def _trocar(tmp, arq):
    """26/11/2026 (teste real: 3 pedidos do Magnific juntos): outro programa lendo o login no instante da troca = "Acesso negado"
    no Windows. Tenta de novo por ~2 s antes de desistir."""
    import time
    for k in range(20):
        try:
            os.replace(tmp, arq)
            return
        except PermissionError:
            if k == 19:
                try:
                    os.remove(tmp)   # não deixa o .tmp do login esquecido na pasta (revisão 1.0.20)
                except OSError:
                    pass
                raise
            time.sleep(0.1)


def ler(arq, migrar=True):
    """o login guardado (dict) ou None. Texto puro antigo: regrava cifrado (com cópia de segurança antes)."""
    import time
    bruto = None
    for k in range(20):   # 26/11: no instante em que outro programa troca o arquivo, abrir dá "Acesso negado": tenta de novo (~2 s)
        try:
            with open(arq, "rb") as f:
                bruto = f.read()
            break
        except PermissionError:
            time.sleep(0.1)
        except OSError:
            return None
    if bruto is None:
        return None
    if not bruto.strip():
        return None
    if os.name != "nt":
        try:
            d = json.loads(bruto.decode("utf-8"))
            return d if isinstance(d, dict) else None
        except (ValueError, UnicodeDecodeError):
            return None
    try:
        login, puro = _abrir(bruto, arq)
    except (ValueError, UnicodeDecodeError):
        return None
    bak = arq + ".bak"
    if login is None:
        # o cifrado não abriu (outro usuário do Windows, arquivo estragado): se houver a cópia do antigo, volta para ela
        if os.path.exists(bak):
            try:
                with open(bak, "rb") as f:
                    velho, era_puro = _abrir(f.read(), bak)
                if velho and era_puro:
                    shutil.copy2(bak, arq)
                    return velho
            except (OSError, ValueError, UnicodeDecodeError):
                pass
        return None
    if not puro:
        # o cifrado abre e a cópia do texto puro já tem 1 dia: não é mais necessária (no Windows, getctime = quando a
        # cópia foi criada)
        try:
            if os.path.exists(bak):   # revisão de segurança 20/10: o cifrado abre → a cópia em texto puro sai já
                os.remove(bak)
        except OSError:
            pass
        return login
    if migrar and pode_cifrar() and (login.get("access_token") or login.get("refresh_token")):
        # 14/12: só converte com a trava na mão e se o arquivo ainda é o que foi lido. Antes podia gravar o login VELHO por cima
        # de um renovado agora por outro programa. Trava ocupada (ou quem chama já está renovando) = fica para a próxima leitura.
        with TravaEntreProgramas(arq, 0.05) as t:
            if t.fd is None:
                return login
            try:
                with open(arq, "rb") as f:
                    if f.read() != bruto:
                        return login
            except OSError:
                return login
            try:
                shutil.copy2(arq, bak)
                gravar(arq, login)
                with open(arq, "rb") as f:
                    conferido, _ = _abrir(f.read(), arq)
                if conferido != login:
                    raise RuntimeError("conferência falhou")
                os.remove(bak)   # revisão de segurança 20/10: o cifrado foi conferido e abre — a cópia em texto puro sai na hora
            except Exception:  # noqa: BLE001 — não deu para cifrar: devolve o arquivo antigo como estava
                try:
                    if os.path.exists(bak):
                        shutil.copy2(bak, arq)
                        os.remove(bak)
                except OSError:
                    pass
    return login
