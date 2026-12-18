"""Testa exportar_xml: XML normal e do podcast; mover a entrega; janela de escolher pasta (fecha sozinha)."""
import sys, re, shutil, pathlib, tempfile, threading, time, ctypes
from urllib.parse import unquote
sys.argv = ["x", "--sem-navegador"]
import os; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # pasta do app, onde quer que esteja
import app
OK, F = [], []
def conf(n, c, x=""):
    (OK if c else F).append(n); print(("  OK   " if c else "  FALHA ") + n + (f"  ({x})" if x != "" else ""))
def caminhos(xml):
    return [pathlib.Path(re.sub(r"^file://(localhost)?/+", "", unquote(u.replace("&amp;", "&"))))
            for u in re.findall(r"<pathurl>(.*?)</pathurl>", pathlib.Path(xml).read_text(encoding="utf-8"))]
tmp = pathlib.Path(tempfile.mkdtemp(prefix="xml teste é "))
proj = app.SAIDA / "VSL-ED-SODAHONEYBOOST-PA-8-152-GOT"
fontes = [proj / f"{proj.name}.xml"] + sorted(proj.rglob("* - com elementos.xml"))[:1]
for fx in fontes:
    print("XML:", fx.name)
    antes = fx.read_bytes()
    novo = app.exportar_xml(fx, tmp / "entrega")
    cs = caminhos(novo)
    pa = novo.parent / f"Arquivos - {novo.stem}"
    conf("XML fora, ao lado da pasta Arquivos", novo.parent == tmp / "entrega" and pa.is_dir())
    conf("todo áudio citado existe e está dentro de Arquivos", cs and all(c.exists() and pa in c.parents for c in cs), len(cs))
    conf("tudo em WAV 48 kHz", all(c.suffix == ".wav" for c in cs) and "<samplerate>44100" not in novo.read_text(encoding="utf-8"))
    conf("XML original do app não mudou", fx.read_bytes() == antes)
    durs_ok = all(abs(app.duracao(c) - app.duracao(c)) < 1 for c in cs)
    # mover a entrega inteira: o app não depende dela; a estrutura relativa se mantém
    movida = tmp / "outro lugar"; shutil.move(str(tmp / "entrega"), str(movida))
    rel = [c.relative_to(tmp / "entrega") for c in cs]
    conf("depois de mover, os mesmos arquivos estão na mesma posição relativa", all((movida / r).exists() for r in rel))
    shutil.move(str(movida), str(tmp / "entrega"))
    # exportar de novo no mesmo lugar substitui sem duplicar
    n1 = len(list(pa.glob("*.wav"))); app.exportar_xml(fx, tmp / "entrega"); n2 = len(list(pa.glob("*.wav")))
    conf("exportar de novo não duplica áudios", n1 == n2, (n1, n2))
print("Janela de escolher pasta (fecha sozinha em 4 s):")
achou = {}
def fechar():
    u = ctypes.windll.user32
    for _ in range(40):
        time.sleep(0.25)
        h = u.FindWindowW(None, "Teste do Gerador - pode ignorar")
        if h:
            time.sleep(1.5); achou["frente"] = u.GetForegroundWindow() == h
            time.sleep(3); u.PostMessageW(h, 0x0010, 0, 0); achou["ok"] = True; return
threading.Thread(target=fechar, daemon=True).start()
r = app.escolher_pasta("Teste do Gerador - pode ignorar", str(tmp))
conf("a janela abriu e cancelar devolve vazio", achou.get("ok") and r == "", (achou, r))
shutil.rmtree(tmp, ignore_errors=True)
print(f"\n{len(OK)} OK, {len(F)} falha(s)", F)

print("Revisão de 23/11: WAV de outra ferramenta na mesma pasta não pode sumir; pasta do app é recusada; emoção ativa")
tmp2 = pathlib.Path(tempfile.mkdtemp(prefix="xml rev "))
fx = proj / f"{proj.name}.xml"
pa = tmp2 / f"Arquivos - {fx.stem}"; pa.mkdir()
alheio = pa / "voz do cliente.wav"; alheio.write_bytes(b"RIFF....nao apagar")
mesmo_nome = pa / "001 - INTERVIEWER.wav"; mesmo_nome.write_bytes(b"RIFF....de outra ferramenta")
app.exportar_xml(fx, tmp2); app.exportar_xml(fx, tmp2)
conf("WAV alheio continua lá depois de 2 exportações", alheio.exists() and alheio.read_bytes().endswith(b"nao apagar"))
conf("WAV alheio com o mesmo nome não foi sobrescrito", mesmo_nome.read_bytes().endswith(b"de outra ferramenta"))
cs2 = caminhos(tmp2 / f"{fx.stem}.xml")
conf("o XML não cita o arquivo alheio", all(c.name not in ("voz do cliente.wav", "001 - INTERVIEWER.wav") for c in cs2), [c.name for c in cs2][:3])
try:
    app.exportar_xml(fx, proj); conf("recusa salvar dentro da pasta do app", False)
except RuntimeError as e:
    conf("recusa salvar dentro da pasta do app", "fora da pasta" in str(e))
fr = app.frases_de("Hello there. [whispers] I have a secret. Keep it. [laughs] Okay.")
conf("emoção ativa antes da frase 2", app.tag_ativa(fr, 2) == "[whispers] ", app.tag_ativa(fr, 2))
conf("frase que já começa com emoção não ganha outra", app.com_tag_ativa(fr, 3, fr[3]) == fr[3])
shutil.rmtree(tmp2, ignore_errors=True)
print(f"\n{len(OK)} OK, {len(F)} falha(s)", F)
