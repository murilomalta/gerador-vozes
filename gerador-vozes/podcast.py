"""Modo podcast do Gerador de Vozes: as falas já geradas viram uma CONVERSA.

Nada aqui muda o áudio das falas: o ritmo (pausas e sobreposições curtas) é feito pela posição e pelo corte dos clipes,
então tudo continua editável no Premiere. Camadas do XML: uma faixa por pessoa, uma faixa de reações por pessoa
(risadas, "yeah"...) e uma de som de sala. Saídas na subpasta "podcast" do projeto:
  sem elementos.mp3/.xml e com elementos.mp3/.xml. Estado (plano, reações): podcast.json.

As reações são sugeridas pelo Codex (plano combinado com ele em 30/10/2026: poucas, guiadas pelo sentido, nunca perto de
promessa/nome/número) ou, sem Codex no PC, por uma regra simples. Só gastam crédito no clique em Gerar.
"""
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import time

A = None   # o app.py (FFMPEG, duracao, frases_de, alinhamento_pronto, CORES_PREMIERE...): configurar() preenche


def configurar(modulo_app):
    global A
    A = modulo_app


# ---------------------------------------------------------------- estado
def _arq(pasta):
    return pathlib.Path(pasta) / "podcast.json"


def ler(pasta):
    e = A.ler_json(_arq(pasta), {})
    e.setdefault("ligado", False)
    e.setdefault("com_elementos", False)
    e.setdefault("transicoes", {})   # "i" -> pausa em segundos depois da fala i (negativo = sobrepõe)
    e.setdefault("elementos", [])    # [{id, quem, texto, fala, frase, borda, offset, ganho_db, ativo, arquivo}]
    e.setdefault("origem", "")
    e.setdefault("quantidade", "medio")
    return e


def salvar(pasta, e):
    tmp = _arq(pasta).with_suffix(".tmp")
    tmp.write_text(json.dumps(e, ensure_ascii=False, indent=1), encoding="utf-8")
    A.trocar(tmp, _arq(pasta))


# ---------------------------------------------------------------- ritmo padrão
def _termina_cortada(t):
    return bool(re.search(r"(\.\.\.|…|,|—|-)\s*$", t.strip()))


def _pausa_padrao(i, f, prox):
    """pausa depois da fala i. Irregular de propósito: intervalo sempre igual denuncia que é montado"""
    t, palavras = f["texto"].strip(), len(prox["texto"].split())
    jitter = ((i * 7) % 5 - 2) * 0.02
    if f["personagem"] == prox["personagem"]:
        return 0.35 + jitter
    if _termina_cortada(t):            # frase cortada: o outro entra em cima
        return -0.08
    if palavras <= 3 or len(t.split()) <= 3:   # troca rápida
        return 0.12 + jitter
    if t.endswith("?"):
        return 0.18 + jitter
    return 0.4 + jitter


def pausas(falas, e):
    out = []
    for i, f in enumerate(falas[:-1]):
        v = e["transicoes"].get(str(i))
        out.append(float(v) if isinstance(v, (int, float)) else _pausa_padrao(i, f, falas[i + 1]))
    return [max(-0.25, min(1.5, x)) for x in out]


# ---------------------------------------------------------------- sugestões de reações
# reação logo depois disto soaria como endosso da promessa: nunca. Chamada para ação ("there's a video...") pode ter "mhm" na pausa.
PROTEGIDO = re.compile(r"\d|\$|%|inches|polegadas|guarantee|garant|\bcure|\bcura|almost impossible|hard as|steel bar|the right way", re.I)


def _regra_simples(falas, quantidade="medio"):
    """sem Codex (não está no PC, não respondeu ou recusou): o próprio app escolhe pelas regras do plano combinado com ele.
    Reações na pausa depois de uma frase, de quem está ouvindo; nunca logo depois de promessa. Sem IA: o editor revisa a lista."""
    pessoas = list(dict.fromkeys(f["personagem"] for f in falas))
    if len(pessoas) < 2:
        return []
    outro = lambda p: next(x for x in pessoas if x != p)
    segundos = sum(len(f["texto"]) for f in falas) / 15.0          # ~15 caracteres por segundo
    por_30 = {"pouco": 1.5, "medio": 4, "bastante": 7.5}.get(quantidade, 4)
    alvo = max(1, round(segundos / 30.0 * por_30))
    risadas, cands = [], []
    for i, f in enumerate(falas):
        frases = A.frases_de(f["texto"])
        for k, fr in enumerate(frases):
            if PROTEGIDO.search(fr) or (i == len(falas) - 1 and k == len(frases) - 1):
                continue
            if len(frases) == 1:
                if len(fr.split()) <= 2 or _termina_cortada(fr):   # "Yeah…" já é reação; frase cortada: o outro já entra em cima
                    continue
                if fr.endswith("?"):
                    risadas.append({"quem": outro(f["personagem"]), "texto": "[chuckles]", "fala": i, "frase": None, "borda": "fim", "offset": 0.05, "ganho_db": -10})
                else:
                    cands.append((i, None, f["personagem"]))
            elif k < len(frases) - 1 or i < len(falas) - 1:
                cands.append((i, k, f["personagem"]))
    els = risadas[:2]
    if len(cands) > alvo - len(els) > 0:   # espalha pelo roteiro em vez de amontoar no começo
        passo = len(cands) / (alvo - len(els))
        cands = [cands[int(n * passo)] for n in range(alvo - len(els))]
    tipos = ["Mhm.", "Yeah.", "Right.", "Uh-huh."]
    for n, (i, k, p) in enumerate(cands[:max(0, alvo - len(els))]):
        els.append({"quem": outro(p), "texto": tipos[n % len(tipos)], "fala": i, "frase": k, "borda": "fim", "offset": 0.05 + (n % 3) * 0.04, "ganho_db": -11})
    return sorted(els, key=lambda x: (x["fala"], x["frase"] if x["frase"] is not None else 99))

QUANTIDADES = {"pouco": "1 ou 2 a cada 30 segundos de fala", "medio": "3 a 5 a cada 30 segundos de fala", "bastante": "6 a 9 a cada 30 segundos de fala"}


def _prompt(falas, quantidade="medio"):
    linhas = []
    for i, f in enumerate(falas):
        for k, fr in enumerate(A.frases_de(f["texto"])):
            linhas.append(f"fala {i} | frase {k} | {f['personagem']}: {fr}")
    pessoas = ", ".join(dict.fromkeys(f["personagem"] for f in falas))
    return f"""Você é um editor de podcast. Abaixo está um roteiro em que cada fala já foi gravada separadamente por vozes de IA.
Sugira ELEMENTOS DE CONVERSA para soar como uma conversa real: reações curtas ("Mhm.", "Yeah.", "Right."), risadinhas e, muito raramente, um comentário de fundo de até 4 palavras.

REGRAS OBRIGATÓRIAS
- Nunca reescreva, resuma nem acrescente informação ao roteiro. Sem promessas, números, nomes, produtos ou opiniões novas.
- Quantidade pedida pelo usuário: {QUANTIDADES.get(quantidade, QUANTIDADES["medio"])}. Procure chegar nesse número (ele pode tirar o que não gostar). Varie os tipos; risadas só onde fizer sentido.
- Nas falas longas use "frase" para a reação entrar no meio da fala do outro, como um ouvinte de verdade.
- Ninguém reage antes de ouvir a informação. Risada só depois de humor real.
- Nunca logo depois de uma promessa de resultado, número ou ressalva: um "yeah" ali soa como endosso. Nas outras frases, mesmo dentro de uma fala longa, um "mhm" na pausa depois da frase é bem-vindo.
- A reação entra na pausa (borda "fim" da frase), nunca em cima de palavra importante.
- Quem reage é quem NÃO está falando naquele momento. Intervalos irregulares; não preencha todo silêncio; não repita o mesmo texto em seguida.
- Risada: use a tag de áudio [chuckles] ou [laughs], sozinha no campo "texto". Nunca escreva "ha ha".
- Use a língua do roteiro.

RITMO: para cada troca entre falas diga a pausa em segundos: positiva = silêncio (0.05 a 1.2), negativa = o próximo entra em cima (no máximo -0.2, só em frase cortada ou troca rápida). Varie.

PESSOAS: {pessoas}
ROTEIRO
{chr(10).join(linhas)}

Se não puder ajudar com este roteiro, responda {{"erro":"o motivo em uma frase"}}.
Caso contrário, responda SOMENTE com um JSON neste formato, sem texto antes ou depois:
{{"elementos":[{{"quem":"NOME","texto":"Mhm.","fala":0,"frase":null,"borda":"fim","offset":0.05,"ganho_db":-10}}],"transicoes":{{"0":0.12,"1":-0.05}}}}
"fala"/"frase" = onde a reação se apoia (frase null = a fala inteira); "borda" = "inicio" ou "fim" desse trecho; "offset" = segundos depois da borda (-0.3 a 0.6); "ganho_db" = -8 a -14; "transicoes" = pausa depois da fala de número indicado."""


def _extrair_json(s):
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, re.S)
    bruto = m.group(1) if m else s[s.find("{"):s.rfind("}") + 1]
    return json.loads(bruto)


def _pedir_codex(falas, espera=240, quantidade="medio"):
    exe = shutil.which("codex.cmd") or shutil.which("codex")
    if not exe:
        raise FileNotFoundError("o Codex não está neste PC")
    with tempfile.TemporaryDirectory() as t:
        saida = pathlib.Path(t, "resposta.txt")
        r = subprocess.run([exe, "exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only", "-C", t, "-o", str(saida), "-"],
                           input=_prompt(falas, quantidade), capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=espera, creationflags=A.SEM_JANELA)
        texto = saida.read_text(encoding="utf-8") if saida.exists() else r.stdout
        if r.returncode != 0 and not texto.strip():
            raise RuntimeError((r.stderr or "o Codex não respondeu").strip()[-200:])
    return _extrair_json(texto)


def validar(plano, falas):
    """o que vier de fora passa por aqui: nada fora do roteiro, nada perto de promessa, texto curto"""
    pessoas = {f["personagem"] for f in falas}
    els = []
    for x in (plano.get("elementos") or [])[:24]:
        try:
            i = int(x["fala"])
            texto = str(x["texto"]).strip()
            quem = str(x["quem"]).strip().upper()
            alvo = falas[i]
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        if quem not in pessoas or not texto or len(texto) > 40 or len(texto.split()) > 5 or re.search(r"\d", texto):
            continue
        frases = A.frases_de(alvo["texto"])
        fr = x.get("frase")
        fr = int(fr) if isinstance(fr, (int, float)) and 0 <= int(fr) < len(frases) else None
        if PROTEGIDO.search(frases[fr] if fr is not None else alvo["texto"]) and fr is None and len(frases) == 1:
            continue
        if fr is not None and PROTEGIDO.search(frases[fr]):
            continue
        els.append({"id": f"r{len(els) + 1}", "quem": quem, "texto": texto, "fala": i, "frase": fr,
                    "borda": "inicio" if x.get("borda") == "inicio" else "fim",
                    "offset": max(-0.3, min(0.6, float(x.get("offset") or 0.05))),
                    "ganho_db": max(-16.0, min(-6.0, float(x.get("ganho_db") or -10))), "ativo": True, "arquivo": ""})
    trans = {}
    for k, v in (plano.get("transicoes") or {}).items():
        try:
            if 0 <= int(k) < len(falas) - 1:
                trans[str(int(k))] = max(-0.25, min(1.5, float(v)))
        except (TypeError, ValueError):
            continue
    return els, trans


class RecusaCodex(Exception):
    pass


def sugerir(pasta, falas, quantidade="medio"):
    """pede o plano ao Codex (ou usa a regra simples). Não gasta crédito de voz. Devolve o estado atualizado."""
    e = ler(pasta)
    e["quantidade"] = quantidade if quantidade in QUANTIDADES else "medio"
    aviso = ""
    try:
        plano = _pedir_codex(falas, quantidade=e["quantidade"])
        if plano.get("erro"):   # recusou: não insiste nem manda em pedaços; o app segue com a regra local
            raise RecusaCodex(str(plano["erro"])[:200])
        els, trans = validar(plano, falas)
        origem = "Codex"
    except RecusaCodex as erro:
        els, trans = validar({"elementos": _regra_simples(falas, e["quantidade"])}, falas)
        origem = "regra do app (o Codex recusou)"
        aviso = f"O Codex recusou este roteiro ({erro}). Montei a lista com a regra do app: confira e tire o que não gostar."
    except Exception as erro:  # sem Codex, sem internet, resposta ruim: o editor não fica parado
        els, trans = validar({"elementos": _regra_simples(falas, e["quantidade"])}, falas)
        origem = "regra do app"
        aviso = f"Montei a lista com a regra do app porque o Codex não respondeu ({str(erro)[:120]})."
    # reação igual já gerada é reaproveitada (não paga de novo)
    velhos = {(v["quem"], v["texto"]): v.get("arquivo") for v in e["elementos"] if v.get("arquivo")}
    for x in els:
        x["arquivo"] = velhos.get((x["quem"], x["texto"]), "")
    e.update(elementos=els, transicoes=trans, origem=origem)
    salvar(pasta, e)
    return e, aviso


def texto_voz(texto):
    """o HeyGen recusa tag sozinha ("empty text after removing tags", testado em 30/10): risada leva um pouco de texto.
    Com texto junto a tag funciona e não é lida como palavra (conferido pelo ouvido do Whisper)."""
    t = texto.strip()
    if re.fullmatch(r"(\[[^\]]+\]\s*)+", t):
        return t + (" Haha." if "laugh" in t.lower() else " Heh.")
    return t


def custo(e):
    return sum(len(texto_voz(x["texto"])) for x in e["elementos"] if x.get("ativo") and not x.get("arquivo"))


def gerar_elementos(pasta, pj, log):
    """sintetiza as reações que faltam (voz de quem reage), tira o silêncio das pontas e aplica o volume. Gasta crédito."""
    e = ler(pasta)
    dest = pathlib.Path(pasta) / "elementos"
    dest.mkdir(exist_ok=True)
    falta = [x for x in e["elementos"] if x.get("ativo") and not x.get("arquivo")]
    A.TRABALHO["total"] = len(falta)
    feitos = 0
    for k, x in enumerate(falta):
        if A.TRABALHO.get("parar"):
            log("Parado por você. O que já foi gerado está salvo.")
            break
        v = pj["vozes"].get(x["quem"])
        if not v:
            log(f"ERRO: {x['quem']} está sem voz neste projeto")
            continue
        A.TRABALHO["agora"] = f"{x['quem']}: {x['texto']}"
        try:
            vid = A.clonar(v["id"], v.get("nome") or x["quem"], log)
            cru = dest / f"_cru_{x['id']}.mp3"
            A.sintetizar(texto_voz(x["texto"]), vid, cru, log, f"{x['quem']} · {x['texto']}")
            final = dest / f"{x['id']} - {re.sub(r'[^A-Za-z0-9 ]', '', x['quem'])}.mp3"
            tira = "silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.02"
            subprocess.run([str(A.FFMPEG), "-y", "-v", "error", "-i", str(cru), "-af",
                            f"{tira},areverse,{tira},areverse,afade=t=in:d=0.005,areverse,afade=t=in:d=0.02,areverse,volume={x['ganho_db']}dB",
                            "-ac", "1", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "192k", str(final)],
                           check=True, creationflags=A.SEM_JANELA)
            if A.duracao_cache(final) < 0.05:
                raise RuntimeError("saiu sem som")
            cru.unlink(missing_ok=True)
            x["arquivo"] = f"elementos/{final.name}"
            salvar(pasta, e)
            feitos += 1
            for p in A.PARTES_PAGAS:
                p.unlink(missing_ok=True)
            A.PARTES_PAGAS.clear()
        except Exception as erro:
            log(f"ERRO em \"{x['texto']}\" ({x['quem']}): {erro}")
        A.TRABALHO["feitas"] = k + 1
    e["com_elementos"] = True
    salvar(pasta, e)
    return feitos


# ---------------------------------------------------------------- linha do tempo
_LIMITES = {}


def limites(p):
    """onde a fala começa e termina de verdade (o silêncio das pontas vira espaço de corte no Premiere)"""
    st = p.stat()
    chave = (str(p), st.st_size, st.st_mtime_ns)
    if chave in _LIMITES:
        return _LIMITES[chave]
    dur = A.duracao_cache(p)
    r = subprocess.run([str(A.FFMPEG), "-hide_banner", "-i", str(p), "-af", "silencedetect=noise=-45dB:d=0.06", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=A.SEM_JANELA)
    ini, fim = 0.0, dur
    inicios = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", r.stderr)]
    fins = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    if inicios and inicios[0] <= 0.02 and fins:
        ini = fins[0]
    if inicios and (len(fins) < len(inicios) or fins[-1] >= dur - 0.05):
        fim = inicios[-1]
    if fim - ini < 0.1:   # fala curtinha demais para confiar na medida: usa o arquivo inteiro
        ini, fim = 0.0, dur
    _LIMITES[chave] = (round(ini, 3), round(fim, 3), round(dur, 3))
    return _LIMITES[chave]


def _instante(x, falas, tempos, pasta):
    """segundo da linha do tempo em que a reação entra"""
    i = x["fala"]
    if i >= len(tempos) or not tempos[i]:
        return None
    t = tempos[i]
    a, b = t["inicio"], t["inicio"] + (t["fim_c"] - t["ini_c"])
    if x.get("frase") is not None:
        frases = A.frases_de(falas[i]["texto"])
        al = A.alinhamento_pronto(pasta, falas[i])
        if al and len(al["frases"]) == len(frases):   # tempo ouvido de verdade
            fr = al["frases"][x["frase"]]
            a, b = t["inicio"] + fr["ini"] - t["ini_c"], t["inicio"] + fr["fim"] - t["ini_c"]
        else:                                         # sem análise: proporcional ao tamanho das frases
            tot = max(1, sum(len(s) for s in frases))
            antes = sum(len(s) for s in frases[:x["frase"]])
            d = b - a
            a, b = a + d * antes / tot, a + d * (antes + len(frases[x["frase"]])) / tot
    return max(0.0, (a if x.get("borda") == "inicio" else b) + float(x.get("offset") or 0))


def linha_do_tempo(pasta, falas, e, com_elementos=False):
    """com_elementos: quem reage ao fim de uma fala e fala logo em seguida começa um pouco depois ("Mhm... Honestly?")"""
    pasta = pathlib.Path(pasta)
    gaps = pausas(falas, e)
    tempos, t = [], 0.0
    reacao_antes = {}
    if com_elementos:
        for x in e["elementos"]:
            i = x["fala"]
            if x.get("ativo") and x.get("arquivo") and x.get("borda") == "fim" and i + 1 < len(falas) \
                    and x.get("frase") in (None, len(A.frases_de(falas[i]["texto"])) - 1) \
                    and falas[i + 1]["personagem"] == x["quem"] and (pasta / x["arquivo"]).exists():
                reacao_antes[i + 1] = max(reacao_antes.get(i + 1, 0), float(x.get("offset") or 0) + A.duracao_cache(pasta / x["arquivo"]) + 0.08)
    for i, f in enumerate(falas):
        p = pasta / f["arquivo"]
        if not p.exists():
            tempos.append(None)
            continue
        ini, fim, dur = limites(p)
        ant = next((tempos[k] for k in range(i - 1, -1, -1) if tempos[k]), None)
        inicio = max(0.0, t)
        if ant:   # sobreposição nunca passa de 1/4 do trecho mais curto (senão come palavra)
            fim_ant = ant["inicio"] + ant["fim_c"] - ant["ini_c"]
            limite = 0.25 * min(ant["fim_c"] - ant["ini_c"], fim - ini)
            inicio = max(inicio, fim_ant - limite)
            if i in reacao_antes:
                inicio = max(inicio, fim_ant + reacao_antes[i])
        tempos.append({"i": i, "quem": f["personagem"], "arquivo": p, "inicio": round(inicio, 3), "ini_c": ini, "fim_c": fim, "dur": dur})
        t = inicio + (fim - ini) + (gaps[i] if i < len(gaps) else 0)
    return tempos


def posicionar_elementos(pasta, falas, tempos, e):
    """reações prontas e ativas com o instante de cada uma. Pula a que cairia enquanto a própria pessoa está falando."""
    pasta = pathlib.Path(pasta)
    out, avisos = [], []
    for x in e["elementos"]:
        if not (x.get("ativo") and x.get("arquivo")):
            continue
        p = pasta / x["arquivo"]
        ins = _instante(x, falas, tempos, pasta)
        if ins is None or not p.exists():
            continue
        d = A.duracao_cache(p)
        fala_junto = any(tt and tt["quem"] == x["quem"] and ins < tt["inicio"] + tt["fim_c"] - tt["ini_c"] and ins + d > tt["inicio"] for tt in tempos)
        if fala_junto:
            nome = {"[chuckles]": "A risadinha", "[laughs]": "A risada"}.get(x["texto"], f"\"{x['texto']}\"")
            avisos.append(f"{nome} de {x['quem']} ficou de fora: {x['quem']} estaria falando nesse momento. Mude para depois de outra fala.")
            continue
        out.append({"quem": x["quem"], "texto": x["texto"], "arquivo": p, "inicio": round(ins, 3), "dur": d, "id": x["id"]})
    return sorted(out, key=lambda y: y["inicio"]), avisos


# ---------------------------------------------------------------- montar (mp3 de ouvir + XML em camadas)
def _ambiente(pasta, dur):
    p = pathlib.Path(pasta) / "podcast" / "som de sala.mp3"
    if p.exists() and A.duracao_cache(p) >= dur:   # o som de sala é sempre igual: só refaz se ficou curto
        return p
    dur += 30   # folga: reações novas não obrigam a refazer
    # bem baixo (uns 35 dB abaixo da fala): a sala não pode ser ouvida, só não pode "sumir" entre as falas
    subprocess.run([str(A.FFMPEG), "-y", "-v", "error", "-f", "lavfi", "-i", f"anoisesrc=color=pink:amplitude=0.0015:seed=7:duration={dur + 1:.2f}",
                    "-af", "lowpass=f=3500,highpass=f=90", "-ac", "1", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "96k", str(p)],
                   check=True, creationflags=A.SEM_JANELA)
    return p


def _assinatura(clipes, dur):
    partes = [round(dur, 3)]
    for c in clipes:
        st = pathlib.Path(c["arquivo"]).stat()
        partes.append([pathlib.Path(c["arquivo"]).name, st.st_size, st.st_mtime_ns, c["inicio"], c.get("ini_c"), c.get("fim_c")])
    return json.dumps(partes)


def _mix(saida, clipes, dur):
    # mesma montagem de antes (mesmos arquivos, mesmas posições): o áudio pronto continua valendo
    marca = pathlib.Path(str(saida) + ".marca")
    assinatura = _assinatura(clipes, dur)
    if pathlib.Path(saida).exists() and marca.exists() and marca.read_text(encoding="utf-8") == assinatura:
        return
    ins, filtros, nomes = [], [], []
    for k, c in enumerate(clipes):
        ins += ["-i", str(c["arquivo"])]
        corte = f"atrim={c.get('ini_c', 0):.3f}:{c['fim_c']:.3f},asetpts=N/SR/TB," if "fim_c" in c else ""
        filtros.append(f"[{k}:a]aresample=44100,aformat=channel_layouts=mono,{corte}adelay={int(round(c['inicio'] * 1000))}:all=1[a{k}]")
        nomes.append(f"[a{k}]")
    filtros.append("".join(nomes) + f"amix=inputs={len(nomes)}:normalize=0:duration=longest,atrim=0:{dur:.3f}[out]")
    r = subprocess.run([str(A.FFMPEG), "-y", "-v", "error", *ins, "-filter_complex", ";".join(filtros), "-map", "[out]", "-ac", "1", "-ar", "48000",
                        "-c:a", "libmp3lame", "-b:a", "192k", str(saida)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=A.SEM_JANELA)
    if r.returncode != 0:
        raise RuntimeError("não consegui juntar o podcast: " + (r.stderr or "")[-300:])
    marca.write_text(assinatura, encoding="utf-8")


def _xml(pasta, titulo, faixas, total_s, saida):
    from urllib.parse import quote
    from xml.sax.saxutils import escape
    tb = 30
    rate = f"<rate><timebase>{tb}</timebase><ntsc>FALSE</ntsc></rate>"
    url = lambda p: "file://localhost/" + quote(pathlib.Path(p).resolve().as_posix(), safe="/:")
    arquivos, mestres, trilhas, marcadores = {}, [], [], []
    nc = 0
    for fx in faixas:
        itens = []
        for c in fx["clipes"]:
            nc += 1
            p = pathlib.Path(c["arquivo"])
            chave = str(p)
            da = max(1, int(c["dur"] * tb))
            if chave not in arquivos:
                fid = f"f{len(arquivos) + 1:03d}"
                arquivos[chave] = fid
                arq = (f'<file id="{fid}"><name>{escape(p.name)}</name><pathurl>{url(p)}</pathurl>{rate}<duration>{da}</duration>'
                       f"<media><audio><samplecharacteristics><depth>16</depth><samplerate>44100</samplerate>"
                       f"</samplecharacteristics><channelcount>1</channelcount></audio></media></file>")
                mestres.append(f'<clip id="m{fid}"><masterclipid>m{fid}</masterclipid><ismasterclip>TRUE</ismasterclip>'
                               f"<name>{escape(p.stem)}</name><duration>{da}</duration>{rate}<media><audio><track>"
                               f'<clipitem id="mc{fid}"><masterclipid>m{fid}</masterclipid><name>{escape(p.stem)}</name>{rate}'
                               f"<duration>{da}</duration><in>0</in><out>{da}</out>{arq}<sourcetrack><mediatype>audio"
                               f"</mediatype><trackindex>1</trackindex></sourcetrack></clipitem></track></audio></media>"
                               f"<labels><label2>{fx['cor']}</label2></labels></clip>")
            fid = arquivos[chave]
            cin, cout = int(c.get("ini_c", 0) * tb), min(da, int(c.get("fim_c", c["dur"]) * tb) + 1)
            ini = int(round(c["inicio"] * tb))
            itens.append(f'<clipitem id="c{nc:03d}" premiereChannelType="mono"><masterclipid>m{fid}</masterclipid>'
                         f"<name>{escape(p.stem)}</name><enabled>TRUE</enabled><duration>{da}</duration>{rate}<start>{ini}</start>"
                         f'<end>{ini + cout - cin}</end><in>{cin}</in><out>{cout}</out><file id="{fid}"/><sourcetrack><mediatype>audio</mediatype>'
                         f"<trackindex>1</trackindex></sourcetrack><labels><label2>{fx['cor']}</label2></labels></clipitem>")
            if c.get("marcar"):
                marcadores.append(f"<marker><name>{escape(c['marcar'])}</name><comment>{escape(fx['nome'])}</comment><in>{ini}</in><out>-1</out></marker>")
        trilhas.append(f'<track currentExplodedTrackIndex="0" totalExplodedTrackCount="1" premiereTrackType="Mono">{"".join(itens)}'
                       f"<enabled>TRUE</enabled><locked>FALSE</locked><outputchannelindex>1</outputchannelindex></track>")
    fim_t = "<enabled>TRUE</enabled><locked>FALSE</locked>"
    total = int(round(total_s * tb)) + 1
    xml = (f'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="4">\n'
           f"<bin><name>{escape(titulo)} - podcast</name><children>{''.join(mestres)}</children></bin>\n"
           f'<sequence id="seq"><name>{escape(titulo)}</name><duration>{total}</duration>{rate}<in>-1</in>'
           f"<out>-1</out><timecode>{rate}<string>00:00:00:00</string><frame>0</frame><displayformat>NDF</displayformat>"
           f"</timecode>{''.join(marcadores)}<media><video><format><samplecharacteristics>{rate}<width>1920</width>"
           f"<height>1080</height><anamorphic>FALSE</anamorphic><pixelaspectratio>square</pixelaspectratio>"
           f"<fielddominance>none</fielddominance></samplecharacteristics></format><track>{fim_t}</track></video>"
           f"<audio><numOutputChannels>2</numOutputChannels><format><samplecharacteristics><depth>16</depth>"
           f"<samplerate>48000</samplerate></samplecharacteristics></format>{''.join(trilhas)}</audio></media></sequence>\n</xmeml>\n")
    pathlib.Path(saida).write_text(xml, encoding="utf-8")


def montar(pasta, falas, titulo=None):
    """refaz as duas versões (sem e com elementos). Não gasta crédito. Falas que faltam ficam de fora."""
    pasta = pathlib.Path(pasta)
    e = ler(pasta)
    (pasta / "podcast").mkdir(exist_ok=True)
    tempos = linha_do_tempo(pasta, falas, e)
    validos = [t for t in tempos if t]
    if not validos:
        return {"erro": "nenhuma fala gerada ainda"}
    fim = max(t["inicio"] + t["fim_c"] - t["ini_c"] for t in validos)
    tempos_com = linha_do_tempo(pasta, falas, e, com_elementos=True)
    validos_com = [t for t in tempos_com if t]
    fim_com = max(t["inicio"] + t["fim_c"] - t["ini_c"] for t in validos_com)
    elementos, avisos = posicionar_elementos(pasta, falas, tempos_com, e)
    if elementos:
        fim_com = max(fim_com, max(x["inicio"] + x["dur"] for x in elementos))
    total = fim + 0.3
    total_com = fim_com + 0.3
    sala = {"arquivo": _ambiente(pasta, max(total, total_com)), "inicio": 0.0, "dur": max(total, total_com) + 1, "fim_c": total, "ini_c": 0.0}
    cores = A.CORES_PREMIERE
    pessoas = list(dict.fromkeys(t["quem"] for t in validos))
    cor = {p: cores[i % len(cores)] for i, p in enumerate(pessoas)}
    base = [{"nome": p, "cor": cor[p], "clipes": [{**t, "marcar": pathlib.Path(t["arquivo"]).stem} for t in validos if t["quem"] == p]} for p in pessoas]
    camada_sala = {"nome": "Som de sala", "cor": "Tan" if "Tan" not in cor.values() else "Brown", "clipes": [sala]}
    nome = pasta.name
    d = pasta / "podcast"
    _xml(pasta, f"{nome} - podcast sem elementos", base + [camada_sala], total, d / f"{nome} - sem elementos.xml")
    _mix(d / "sem elementos.mp3", validos + [sala], total)
    saida = {"sem_mp3": str(d / "sem elementos.mp3"), "sem_xml": str(d / f"{nome} - sem elementos.xml"), "avisos": avisos, "duracao": round(total, 2)}
    com_xml = d / f"{nome} - com elementos.xml"
    com_mp3 = d / "com elementos.mp3"
    # onde cada reação cai na versão final (o ▶ da lista toca a partir de um pouco antes)
    atual = ler(pasta)
    atual["posicoes"] = {x["id"]: x["inicio"] for x in elementos}
    salvar(pasta, atual)
    if elementos:
        reacoes = [{"nome": f"Reações {p}", "cor": cor.get(p, cores[0]),
                    "clipes": [x for x in elementos if x["quem"] == p]} for p in pessoas if any(x["quem"] == p for x in elementos)]
        base_com = [{"nome": p, "cor": cor[p], "clipes": [{**t, "marcar": pathlib.Path(t["arquivo"]).stem} for t in validos_com if t["quem"] == p]} for p in pessoas]
        sala_com = {**sala, "fim_c": total_com}
        _xml(pasta, f"{nome} - podcast com elementos", base_com + reacoes + [{**camada_sala, "clipes": [sala_com]}], total_com, com_xml)
        _mix(com_mp3, validos_com + [{**x, "ini_c": 0.0, "fim_c": x["dur"]} for x in elementos] + [sala_com], total_com)
        saida.update(com_mp3=str(com_mp3), com_xml=str(com_xml))
    else:
        com_xml.unlink(missing_ok=True)
        com_mp3.unlink(missing_ok=True)
    return saida


def estado_para_tela(pasta):
    pasta = pathlib.Path(pasta)
    e = ler(pasta)
    d = pasta / "podcast"
    nome = pasta.name
    def v(p):
        return int(p.stat().st_mtime) if p.exists() else 0
    return {**e, "custo": custo(e), "codex": bool(shutil.which("codex.cmd") or shutil.which("codex")),
            "sem_v": v(d / "sem elementos.mp3"), "com_v": v(d / "com elementos.mp3"),
            "sem_xml": str(d / f"{nome} - sem elementos.xml") if (d / f"{nome} - sem elementos.xml").exists() else "",
            "com_xml": str(d / f"{nome} - com elementos.xml") if (d / f"{nome} - com elementos.xml").exists() else ""}
