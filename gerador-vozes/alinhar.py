"""Ouvido do Gerador de Vozes: descobre em que segundo cada FRASE do texto começa e termina no áudio.

Roda local (faster-whisper "medium", já baixado; GPU se der, senão CPU) e fica aberto enquanto o app está aberto,
para carregar o modelo uma vez só. Protocolo: o app manda 1 linha JSON por pedido no stdin
  {"audio": "...mp3", "frases": ["...", ...], "saida": "...json"}
e este programa grava o resultado em "saida" e responde no stdout "ok" (ou "erro <motivo>").
Se o app fechar (stdin acaba), este programa sai sozinho.
"""
import difflib
import json
import os
import pathlib
import re
import sys

# UTF-8 dos dois lados: sem isto o Windows lê "Automações" estragado e o arquivo "não existe"
sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")
PROTOCOLO = sys.stdout
sys.stdout = sys.stderr   # qualquer print de biblioteca vai para o log, nunca para o protocolo


def carregar_modelo():
    try:
        import torch
        lib = pathlib.Path(torch.__file__).parent / "lib"
        os.add_dll_directory(str(lib))
        os.environ["PATH"] = str(lib) + os.pathsep + os.environ["PATH"]
    except Exception:
        pass
    from faster_whisper import WhisperModel
    # "medium" é o bastante para achar as frases. No PC de outro editor pode já existir o "large-v3" (baixado pelo
    # Transcrever do Duck Right Click): usa ele em vez de baixar mais 1,5 GB. Nenhum dos dois: baixa o medium.
    from faster_whisper.utils import download_model
    nome = "medium"
    for candidato in ("medium", "large-v3"):
        try:
            download_model(candidato, local_files_only=True)   # só confere se já está no PC (não baixa nada)
            nome = candidato
            break
        except Exception:
            continue
    try:
        return WhisperModel(nome, device="cuda", compute_type="float16")
    except Exception as e:  # sem GPU NVIDIA (ou ocupada; AMD não tem Whisper no Windows): CPU, mais lento mas funciona
        print("GPU indisponível, usando CPU:", e, flush=True)
        return WhisperModel(nome, device="cpu", compute_type="int8")


def norm(p):
    return re.sub(r"[^a-z0-9à-ÿ]", "", p.lower())


def alinhar(modelo, audio, frases):
    from faster_whisper.audio import decode_audio
    som = decode_audio(audio, sampling_rate=16000)
    dur = len(som) / 16000.0
    # beam 1: ~2x mais rápido; o texto ouvido só serve para achar o tempo das frases (o texto certo é o do roteiro)
    segs, _ = modelo.transcribe(som, beam_size=1, word_timestamps=True, vad_filter=False,
                                condition_on_previous_text=False)
    palavras = [w for s in segs for w in (s.words or [])]
    ouv = [(norm(w.word), w.start, w.end) for w in palavras if norm(w.word)]
    # tokens do roteiro, cada um sabendo de que frase é
    tok, dono = [], []
    for i, f in enumerate(frases):
        for p in f.split():
            if norm(p):
                tok.append(norm(p))
                dono.append(i)
    sm = difflib.SequenceMatcher(None, tok, [o[0] for o in ouv], autojunk=False)
    par = {}   # token do roteiro -> palavra ouvida
    for a, b, n in sm.get_matching_blocks():
        for k in range(n):
            par[a + k] = b + k
    casados = len(par) / max(1, len(tok))
    # faixa de palavras ouvidas de cada frase
    faixa = []
    for i in range(len(frases)):
        js = [par[k] for k in range(len(tok)) if dono[k] == i and k in par]
        faixa.append([min(js), max(js)] if js else None)
    # palavras ouvidas entre duas frases que não casaram com nada: vão para a frase de antes ou de depois,
    # na proporção das palavras do roteiro que ficaram sem par no fim de uma e no começo da outra
    for i in range(len(frases) - 1):
        if not faixa[i] or not faixa[i + 1]:
            continue
        sobra = faixa[i + 1][0] - faixa[i][1] - 1
        if sobra <= 0:
            continue
        ks_i = [k for k in range(len(tok)) if dono[k] == i]
        ks_j = [k for k in range(len(tok)) if dono[k] == i + 1]
        fim_sem = 0   # palavras sem par no FIM da frase i
        for k in reversed(ks_i):
            if k in par:
                break
            fim_sem += 1
        ini_sem = 0   # palavras sem par no COMEÇO da frase i+1
        for k in ks_j:
            if k in par:
                break
            ini_sem += 1
        tot = fim_sem + ini_sem
        vai_antes = round(sobra * fim_sem / tot) if tot else 0
        faixa[i][1] += vai_antes
        faixa[i + 1][0] = faixa[i][1] + 1
    out = []
    for i, f in enumerate(frases):
        if faixa[i]:
            ini, fim = ouv[faixa[i][0]][1], ouv[faixa[i][1]][2]
        else:
            ini = fim = None
        out.append({"texto": f, "ini": ini, "fim": fim})
    # frases sem par: ficam entre as vizinhas (marcadas como incertas)
    for i, o in enumerate(out):
        if o["ini"] is None:
            ant = next((out[k]["fim"] for k in range(i - 1, -1, -1) if out[k]["fim"] is not None), 0.0)
            dep = next((out[k]["ini"] for k in range(i + 1, len(out)) if out[k]["ini"] is not None), dur)
            o["ini"], o["fim"], o["incerta"] = ant, dep, True
    # pontos de corte: no meio da pausa entre uma frase e a próxima
    for i, o in enumerate(out):
        o["a"] = 0.0 if i == 0 else round((out[i - 1]["fim"] + o["ini"]) / 2, 3)
    for i, o in enumerate(out):
        o["b"] = round(dur, 3) if i == len(out) - 1 else out[i + 1]["a"]
        o["ini"], o["fim"] = round(o["ini"], 3), round(o["fim"], 3)
    # tempo de cada palavra do roteiro (baixar só um trecho selecionado). Palavra não ouvida usa o tempo da vizinha.
    tokens, ult = [], 0.0
    for k in range(len(tok)):
        if k in par:
            ini, fim = ouv[par[k]][1], ouv[par[k]][2]
            ult = fim
        else:
            ini = fim = ult
        tokens.append({"ini": round(ini, 3), "fim": round(fim, 3)})
    return {"dur": round(dur, 3), "frases": out, "confianca": round(casados, 3), "tokens": tokens,
            "ouvido": " ".join(w.word.strip() for w in palavras)}


def main():
    modelo = None
    for linha in sys.stdin:
        linha = linha.strip()
        if not linha:
            continue
        try:
            pedido = json.loads(linha)
            if modelo is None:
                modelo = carregar_modelo()
            try:
                res = alinhar(modelo, pedido["audio"], pedido["frases"])
            except (RuntimeError, OSError) as e:
                # a placa de vídeo carregou o modelo mas falhou ao usar (falta DLL do CUDA, memória cheia): sem isto
                # TODO pedido daria erro para sempre. Passa para o processador e tenta de novo uma vez.
                if "cuda" not in str(e).lower() and "cublas" not in str(e).lower() and "cudnn" not in str(e).lower():
                    raise
                print("GPU falhou ao analisar, passando para a CPU:", e, flush=True)
                from faster_whisper import WhisperModel
                modelo = WhisperModel("medium", device="cpu", compute_type="int8")
                res = alinhar(modelo, pedido["audio"], pedido["frases"])
            res["chave"] = pedido.get("chave", "")
            tmp = pedido["saida"] + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(res, f, ensure_ascii=False)
            os.replace(tmp, pedido["saida"])
            PROTOCOLO.write("ok\n")
        except Exception as e:  # noqa: BLE001
            PROTOCOLO.write("erro " + str(e).replace("\n", " ")[:300] + "\n")
        PROTOCOLO.flush()


if __name__ == "__main__":
    main()
