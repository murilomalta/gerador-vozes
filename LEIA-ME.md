# Gerador de Vozes D1

Programa da Duck que transforma o roteiro (copy) em vozes: HeyGen ou ElevenLabs, com revisão, regravação de trechos,
emoções, podcast e XML para o Premiere.

## Como baixar e abrir (o jeito mais simples, sem instalar nada novo)

1. Aqui no GitHub, clique no botão verde **Code** → **Download ZIP**.
2. Extraia o ZIP numa pasta sua (ex.: `C:\Duck\gerador-vozes-codigo`). Tem de ficar assim, lado a lado:
   - `gerador-vozes\` (o programa)
   - `assets\` (arquivos de apoio do HeyGen e da ElevenLabs)
3. Dê duplo clique em `gerador-vozes\abrir.vbs`. O programa abre numa janela própria, sem janela preta.

**Pré-requisitos (já estão no seu PC se o Duck Manager funciona):**
- Duck Manager instalado e com a base do Duck preparada (é o Python que o programa usa).
- HeyGen e/ou ElevenLabs conectados em **Duck Manager › Conexões**. As suas chaves ficam só no seu PC, nunca neste repositório.

Seus projetos, vozes e configurações são os mesmos do Gerador instalado pelo Duck Manager
(`%APPDATA%\Duck\gerador-vozes` e `Documentos\Gerador de Vozes D1`): trocar de uma cópia para a outra não perde nada.

## Como mexer no programa e mandar para o Murilo

Use o **GitHub Desktop** (desktop.github.com): *File › Clone repository* → escolha `gerador-vozes`.
1. Crie uma ramificação para a sua mudança (*Branch › New branch*, ex.: `alice-ajuste-x`). Não mexa direto em `main`.
2. Edite os arquivos, abra o programa pelo `abrir.vbs` e teste.
3. Rode os testes (não gastam crédito): `gerador-vozes\testes\t_*.py` com o Python do Duck.
4. *Commit* com uma frase do que mudou → *Publish branch* → *Create pull request*.
5. O Murilo revisa e junta. **Só ele publica a versão nova para todos os editores** (pelo Duck Manager).

## O que NÃO está aqui (de propósito)
Projetos e áudios gerados, configurações, vozes e chaves de cada pessoa, e o publicador do Duck Manager.
