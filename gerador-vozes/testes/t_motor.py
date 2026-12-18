"""Conta/modelo (HeyGen x ElevenLabs direto) sem gastar: HeyGen e ElevenLabs de mentira, config em memória."""
import sys, json, shutil, subprocess, pathlib, tempfile
sys.argv = ["x", "--sem-navegador"]
import os; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # pasta do app, onde quer que esteja
import app
OK, F = [], []
def conf(n, c, x=""):
    (OK if c else F).append(n); print(("  OK   " if c else "  FALHA ") + n + (f"  ({x})" if x != "" else ""))
tmp = pathlib.Path(tempfile.mkdtemp())
app.CLONES_ELEVEN = tmp / "clones_elevenlabs.json"
CFG = {"biblioteca": "", "pastas": None, "aceitas": []}
app.config = lambda: dict(CFG); app.salvar_config = lambda c: CFG.update(c)
def tom(d, s=1.0, h=400):
    subprocess.run([str(app.FFMPEG), "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={h}:duration={s}", "-ac", "1", "-c:a", "libmp3lame", str(d)], check=True, creationflags=app.SEM_JANELA)
HG_PED, EL_PED = [], []
class M:
    def call(self, nome, a, tentativas=1):
        HG_PED.append(a); return {"audio_url": "fake://x", "engine": "elevenlabs"}
class H:
    m = M()
    def usuario(self): return {"subscription": {"credits": {"api": {"remaining": 1234}}}}
app.hg = lambda: H(); app.baixar = lambda u, d: tom(d, 1.0, 300)
app.clonar_heygen_orig = app.clonar
app.CLONES = tmp / "clones_heygen.json"; app.CLONES.write_text(json.dumps({"lib:A.mp3": "hgA", "lib:B.mp3": "hgB"}))
app.caminho_audio = lambda i: AUD
AUD = tmp / "voz.mp3"; tom(AUD, 3)
app.chaves_eleven = lambda: ["chave-um", "chave-dois"]
class R:
    def __init__(s, j=None, c=b""): s._j, s.content, s.ok, s.text = j, c, True, ""
    def json(s): return s._j
def eleven_falso(metodo, caminho, chave, **kw):
    EL_PED.append((metodo, caminho, chave))
    if caminho == "/user/subscription": return R({"character_limit": 100000, "character_count": 2500 if chave == "chave-um" else 100000, "tier": "creator"})
    if caminho == "/models": return R([{"model_id": "eleven_v3", "name": "Eleven v3", "can_do_text_to_speech": True}, {"model_id": "eleven_sts", "can_do_text_to_speech": False}])
    if caminho == "/voices/add": return R({"voice_id": "el-" + chave[-3:] + str(len(EL_PED))})
    if caminho.startswith("/voices/"): return R({})
    if caminho.startswith("/text-to-speech/"):
        d = tmp / "el.mp3"; tom(d, 1.0, 700); return R(c=d.read_bytes())
    raise AssertionError(caminho)
app._eleven = eleven_falso
mapa = {"A": {"id": "lib:A.mp3", "nome": "A"}, "B": {"id": "lib:B.mp3", "nome": "B"}}
titulo = "zz motor"; p = app.SAIDA / titulo; shutil.rmtree(p, ignore_errors=True)
fs = [{"personagem": "A", "texto": "Um."}, {"personagem": "B", "texto": "Dois."}]
print("1) HeyGen (padrão, como sempre)")
conf("começa no HeyGen", app.motor()["tipo"] == "heygen" and app.motor()["modelo"] == "padrao")
app.gerar(titulo, fs, mapa)
fala = [x for x in HG_PED if "text" in x]   # (as outras chamadas são "a voz ainda existe?", sem custo)
conf("2 pedidos ao HeyGen, no modelo padrão dele (sem o antigo pedido de ElevenLabs)", len(fala) == 2 and "engine" not in fala[0] and "model" not in fala[0], fala[:1])
CFG["motor_modelo"] = "heygen-voice-1"; conf("opção antiga 'HeyGen Voice 1' vira o padrão", app.motor()["modelo"] == "padrao"); CFG["motor_modelo"] = ""
conf("nome na tela diz que não é ElevenLabs", "não é ElevenLabs" in app.MODELOS_HEYGEN[0]["nome"])
print("2) contas e créditos")
contas, modelos = app.info_contas(forcar=True)
conf("HeyGen + 2 ElevenLabs", [c["nome"] for c in contas] == ["HeyGen", "ElevenLabs 1", "ElevenLabs 2"], [c["nome"] for c in contas])
conf("créditos de cada uma", [c["creditos"] for c in contas] == [1234, 97500, 0], [c["creditos"] for c in contas])
conf("só modelos de texto→fala", [m["id"] for m in modelos] == ["eleven_v3"], modelos)
conf("chave não aparece em lugar nenhum", "chave-um" not in json.dumps(contas))
print("3) troca para ElevenLabs 1 e acrescenta uma fala")
CFG["motor_conta"] = contas[1]["id"]
conf("motor = eleven v4", app.motor()["tipo"] == "eleven" and app.motor()["modelo"] == "eleven_v4")
fs2 = [fs[0], {"personagem": "A", "texto": "Nova."}, fs[1]]
c = app.custo_gerar(titulo, fs2, mapa); conf("custo = só a nova", (c["total"], c["falas"]) == (5, 1), c)
EL_PED.clear(); HG_PED.clear(); app.gerar(titulo, fs2, mapa)
tts = [x for x in EL_PED if x[1].startswith("/text-to-speech/")]
conf("1 fala paga no ElevenLabs, nada no HeyGen", len(tts) == 1 and not [x for x in HG_PED if "text" in x], (tts, HG_PED))
conf("clonou a voz A na conta 1", any(x[1] == "/voices/add" and x[2] == "chave-um" for x in EL_PED))
arqs = sorted(x.name for x in p.glob("0*.mp3")); conf("3 arquivos", arqs == ["001 - A.mp3", "002 - A.mp3", "003 - B.mp3"], arqs)
conf("áudio novo é mp3 de verdade", app.e_mp3(p / "002 - A.mp3"))
print("4) modelo diferente = gera de novo só se mudar texto")
CFG["motor_modelo"] = "eleven_multilingual_v2"
c = app.custo_gerar(titulo, fs2, mapa); conf("trocar modelo não regera o que está pronto", c["total"] == 0, c)
print("5) voz do HeyGen numa conta do ElevenLabs")
try:
    app.clonar("hg:xyz", "Fulana", print); conf("recusa voz do HeyGen no ElevenLabs", False)
except RuntimeError as e:
    conf("recusa voz do HeyGen no ElevenLabs", "é do HeyGen" in str(e))
print("6) conta que sumiu do Manager volta para o HeyGen")
CFG["motor_conta"] = "eleven:naoexiste"; conf("volta para o HeyGen", app.motor()["tipo"] == "heygen")
shutil.rmtree(p, ignore_errors=True); shutil.rmtree(tmp, ignore_errors=True)
print(f"\n{len(OK)} OK, {len(F)} falha(s)", F)
