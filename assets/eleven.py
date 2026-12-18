# ElevenLabs para o Duck (14/10/2026) — chamado pelo tools/elevenlabs.js via tools/_ia.js.
#   python eleven.py <job.json>
# job: modo ("limpar" | "trocar" | "vozes"), entrada (WAV exportado pelo Premiere), saida (.mp3),
#      voz (voice_id, no "trocar"), ruido (bool: tirar ruído de fundo no "trocar"), ffmpeg, progress, result
# Chaves: as da aba Conexões do Duck Manager (%APPDATA%\Duck\elevenlabs.dat, cifrado pelo Windows,
# uma por linha). Se uma conta acabar os créditos, tenta a próxima.
import json
import os
import shutil
import subprocess
import sys
import time

import requests

API = "https://api.elevenlabs.io/v1"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
APPDATA = os.environ.get("APPDATA", os.path.expanduser("~"))
VOZES = os.path.join(APPDATA, "Duck", "eleven-vozes.json")
PEDACO = 240  # trocar voz: manda em pedaços de até 4 min (o limite da ElevenLabs por pedido é menor que um VSL)
# 30/10 (revisão de dinheiro): partes que a ElevenLabs JÁ devolveu (e cobrou) ficam guardadas aqui, com o nome = assinatura
# (conteúdo do pedaço enviado + modo + voz + ajustes). Antes, uma parte que falhava no meio jogava fora as já pagas e a nova
# rodada pagava tudo de novo. Saem quando o trabalho termina certo; sobras com mais de 7 dias saem sozinhas.
CACHE = os.path.join(os.environ.get("TEMP", "."), "duck", "eleven-partes")


def _dpapi(dados, entropia):
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def blob(b):
        buf = ctypes.create_string_buffer(b, len(b))
        return BLOB(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    ent, _b1 = blob(dados)
    ext, _b2 = blob(entropia)
    saida = BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(ent), None, ctypes.byref(ext), None, None, 0, ctypes.byref(saida)):
        return None
    try:
        return ctypes.string_at(saida.pbData, saida.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(saida.pbData)


def chaves():
    if sys.platform == "darwin":
        # Mac (13/11/2026): o Duck Manager do Mac guarda nas Chaves do macOS ("Duck ElevenLabs" / "chaves", separadas por vírgula)
        try:
            r = subprocess.run(["security", "find-generic-password", "-s", "Duck ElevenLabs", "-a", "chaves", "-w"],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
            ks = [k.strip() for k in r.stdout.decode("utf-8", "replace").replace("\n", ",").split(",") if k.strip()]
        except Exception:  # noqa: BLE001
            ks = []
        if ks:
            return ks
        raise RuntimeError("conecte a ElevenLabs primeiro: Duck Manager do Mac › Conexões › ElevenLabs")
    arq = os.path.join(APPDATA, "Duck", "elevenlabs.dat")
    if os.path.exists(arq):
        with open(arq, "rb") as f:
            txt = (_dpapi(f.read(), b"duck-conexao") or b"").decode("utf-8", "replace")
        ks = [k.strip() for k in txt.splitlines() if k.strip()]
        if ks:
            return ks
    raise RuntimeError("conecte a ElevenLabs primeiro: Duck Manager › aba Conexões › ElevenLabs")


def say(job, etapa, msg, frac=-1.0, falta=-1):
    try:
        with open(job["progress"], "w", encoding="utf-8") as f:
            f.write(f"{etapa}|0|{msg}|{int(time.time())}|{frac:.4f}|{int(falta)}")
    except OSError:
        pass


def cancelou(job):
    """23/10: ele apertou Cancelar no Processos (o Duck cria este arquivo); conferido antes de cada parte paga"""
    c = job.get("cancelar")
    return bool(c) and os.path.exists(c)


def ffmpeg_de(given):
    if given and os.path.exists(given):
        return given
    achado = shutil.which("ffmpeg")
    if achado:
        return achado
    import glob
    duck = os.path.join(os.environ.get("LOCALAPPDATA", ""), "DuckBase", "ffmpeg", "bin", "ffmpeg.exe")   # 24/11/2026: o da base do Duck (o Duck Manager instala)
    if os.path.exists(duck):
        return duck
    base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages")
    hits = glob.glob(os.path.join(base, "*FFmpeg*", "**", "ffmpeg.exe"), recursive=True)
    hits += glob.glob(os.path.join(os.environ.get("LOCALAPPDATA", ""), "UniversalMediaDownloader", "engines", "ffmpeg", "**", "ffmpeg.exe"), recursive=True)   # o do Duck Downloader
    if not hits:
        raise RuntimeError("não achei o ffmpeg")
    return hits[0]


def run(cmd):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    if p.returncode != 0:
        raise RuntimeError("ffmpeg: " + " / ".join(p.stderr.decode("utf-8", "replace").strip().splitlines()[-2:]))
    return p


def duracao(ffmpeg, arq):
    p = subprocess.run([ffmpeg, "-i", arq], stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    import re
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", p.stderr.decode("utf-8", "replace"))
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0.0


def pedir(ks, metodo_url, arquivo, campos, nome_arq):
    """manda o áudio; se a conta não tiver crédito / a chave falhar, tenta a próxima conta"""
    ultimo = ""
    for i, k in enumerate(ks):
        with open(arquivo, "rb") as f:
            r = requests.post(metodo_url, headers={"xi-api-key": k}, data=campos,
                              files={"audio": (nome_arq, f, "audio/mpeg")}, timeout=900)
        if r.ok:
            return r, i
        try:
            det = r.json().get("detail", {})
            det = det.get("message", det) if isinstance(det, dict) else det
        except ValueError:
            det = r.text[:200]
        ultimo = f"{r.status_code}: {det}"
        if r.status_code in (401, 402, 429) or "quota" in str(det).lower() or "credit" in str(det).lower():
            continue  # próxima conta
        break
    raise RuntimeError("a ElevenLabs recusou (" + ultimo + ")")


def assinatura(arq, *ajustes):
    """impressão digital do pedaço enviado + o que muda o resultado (modo, voz, ajustes)"""
    import hashlib
    h = hashlib.sha1()
    with open(arq, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    h.update(json.dumps(ajustes, sort_keys=True, ensure_ascii=False).encode("utf-8"))
    return h.hexdigest()[:24]


def limpar_cache_velho(dias=7):
    try:
        for n in os.listdir(CACHE):
            p = os.path.join(CACHE, n)
            if time.time() - os.path.getmtime(p) > dias * 86400:
                os.remove(p)
    except OSError:
        pass


def vozes(ks):
    out = []
    r = requests.get(f"{API}/voices", headers={"xi-api-key": ks[0]}, timeout=60)
    r.raise_for_status()
    for v in r.json().get("voices", []):
        out.append({"id": v.get("voice_id"), "nome": v.get("name", "?"), "tipo": v.get("category", ""), "preview": v.get("preview_url") or ""})
    out.sort(key=lambda v: (v["tipo"] == "premade", v["nome"].lower()))
    os.makedirs(os.path.dirname(VOZES), exist_ok=True)
    with open(VOZES, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    return out


def main(job_path):
    with open(job_path, encoding="utf-8") as f:
        job = json.load(f)
    res = {"ok": False}
    try:
        ks = chaves()
        # 09/12/2026 (ferramenta Áudio): "conta" = usar SÓ aquela conta (o 1 é a 1ª chave); sem ela = todas, em ordem
        # 11/12/2026 (revisão): "conta_id" (o código da chave) vale mais que a posição: se a ordem das chaves mudar
        # entre a escolha e o envio, a posição apontaria para OUTRA conta (gasto na conta errada)
        if job.get("conta_id"):
            import hashlib
            ks = [k for k in ks if "el-" + hashlib.sha1(k.encode("utf-8")).hexdigest()[:10] == job["conta_id"]]
            if not ks:
                raise RuntimeError("essa conta da ElevenLabs não está mais conectada (Duck Manager › Conexões)")
        elif job.get("conta"):
            i = int(job["conta"]) - 1
            if not 0 <= i < len(ks):
                raise RuntimeError("essa conta da ElevenLabs não está mais conectada (Duck Manager › Conexões)")
            ks = [ks[i]]
        modo = job["modo"]
        if modo == "vozes":
            res["vozes"] = vozes(ks)
            res["ok"] = True
            return
        ffmpeg = ffmpeg_de(job.get("ffmpeg"))
        work = os.path.splitext(job["saida"])[0] + "_partes"
        os.makedirs(work, exist_ok=True)
        os.makedirs(os.path.dirname(job["saida"]), exist_ok=True)
        dur = duracao(ffmpeg, job["entrada"])
        # MP3 alto (o envio fica menor e mais rápido; a ElevenLabs aceita)
        if modo == "limpar":
            partes = [(0.0, dur)]
        else:
            n = max(1, int((dur + PEDACO - 1) // PEDACO))
            partes = [(i * dur / n, dur / n) for i in range(n)]
        saidas = []
        guardadas = []        # 30/10: partes prontas (pagas agora ou numa rodada anterior) guardadas em CACHE
        reaproveitadas = 0
        os.makedirs(CACHE, exist_ok=True)
        limpar_cache_velho()
        t0 = time.time()
        for i, (ini, d) in enumerate(partes):
            if cancelou(job):   # antes de mandar a próxima parte (cada parte é cobrada)
                res["cancelado"] = True
                res["erro"] = ("Cancelado: nada foi enviado à ElevenLabs (nada cobrado)." if not i else
                               f"Cancelado: {i} de {len(partes)} parte(s) já foram feitas e cobradas na ElevenLabs e ficaram "
                               "guardadas (rodar de novo com o mesmo trecho e a mesma voz reaproveita, sem pagar de novo). "
                               "As outras não foram enviadas. Nada entrou na timeline.")
                return
            nome = "Limpando a voz" if modo == "limpar" else "Trocando a voz"
            frac = 0.05 + 0.9 * i / len(partes)
            falta = -1 if i == 0 else (time.time() - t0) / i * (len(partes) - i)
            say(job, "enviando", f"{nome} na ElevenLabs… {i + 1} de {len(partes)}" if len(partes) > 1 else f"{nome} na ElevenLabs…", frac, falta)
            mp3 = os.path.join(work, f"envio{i}.mp3")
            run([ffmpeg, "-y", "-v", "error", "-ss", f"{ini:.3f}", "-t", f"{d:.3f}", "-i", job["entrada"], "-ac", "1", "-ar", "44100", "-b:a", "192k", mp3])
            campos = {} if modo == "limpar" else {"model_id": "eleven_multilingual_sts_v2", "remove_background_noise": "true" if job.get("ruido") else "false"}
            if modo != "limpar" and isinstance(job.get("ajustes"), dict):   # 09/12: estabilidade/semelhança da ferramenta Áudio
                campos["voice_settings"] = json.dumps(job["ajustes"])
            guardada = os.path.join(CACHE, assinatura(mp3, modo, job.get("voz", "") if modo != "limpar" else "", campos, "mp3_44100_192") + ".mp3")
            o = os.path.join(work, f"volta{i}.mp3")
            if os.path.isfile(guardada) and os.path.getsize(guardada) > 0:
                shutil.copyfile(guardada, o)   # já paga numa rodada que falhou depois: não paga de novo
                reaproveitadas += 1
            else:
                try:
                    if modo == "limpar":
                        r, conta = pedir(ks, f"{API}/audio-isolation", mp3, {}, os.path.basename(mp3))
                    else:
                        r, conta = pedir(ks, f"{API}/speech-to-speech/{job['voz']}?output_format=mp3_44100_192", mp3, campos, os.path.basename(mp3))
                except Exception as e:  # noqa: BLE001
                    if guardadas:
                        raise RuntimeError(f"{e}. {len(guardadas)} de {len(partes)} parte(s) já foram feitas e cobradas na ElevenLabs e "
                                           "ficaram guardadas: rodar de novo com o mesmo trecho e a mesma voz reaproveita (só paga o "
                                           "que falta)") from e
                    raise
                if conta:
                    res["conta"] = conta + 1
                with open(guardada + ".tmp", "wb") as f:
                    f.write(r.content)
                os.replace(guardada + ".tmp", guardada)
                shutil.copyfile(guardada, o)
            guardadas.append(guardada)
            saidas.append(o)
        say(job, "juntando", "Juntando o resultado…", 0.96)
        lst = os.path.join(work, "lista.txt")
        with open(lst, "w", encoding="utf-8") as f:
            for s in saidas:
                f.write("file '" + s.replace("'", "'\\''") + "'\n")
        # WAV 48 kHz com o MESMO tamanho do trecho (cabe certinho no lugar dele)
        run([ffmpeg, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, "-af", f"apad,atrim=0:{dur:.3f}", "-ar", "48000", "-ac", "2", job["saida"]])
        shutil.rmtree(work, ignore_errors=True)
        for g in guardadas:   # 30/10: deu certo: as partes guardadas não servem mais (rodar de novo = geração nova, de propósito)
            try:
                os.remove(g)
            except OSError:
                pass
        res.update(ok=True, arquivo=job["saida"], segundos=round(dur, 2), partes=len(partes), reaproveitadas=reaproveitadas)
    except Exception as e:  # noqa: BLE001
        res["erro"] = str(e)
    finally:
        with open(job["result"], "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False)
        if res.get("cancelado"):
            say(job, "cancelado", res["erro"])
        elif res.get("ok"):
            say(job, "fim", "Pronto", 1)
        else:
            say(job, "erro", res.get("erro", "falhou"))


if __name__ == "__main__":
    main(sys.argv[1])
