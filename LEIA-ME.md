# 🔖 Salvos do X

Um app no seu computador que traz **todos** os seus Salvos do X, inclusive os mais antigos,
guarda imagens e vídeos e deixa tudo pesquisável na hora. Sem colar código, sem extensão.

## Como usar (Windows)

1. Descompacte a pasta `salvos-x` num lugar fixo (por exemplo, `Documentos\salvos-x`).
2. Dê **dois cliques em `INICIAR.bat`**.
   - Na primeira vez ele prepara tudo sozinho (1 a 3 minutos). Se faltar o Python, ele instala ou mostra onde baixar.
   - O app abre no navegador em `http://localhost:8765`. Deixe a janela preta aberta enquanto usa.
3. Clique em **Sincronizar**.
4. Uma janela do Chrome abre sozinha. **Na primeira vez, entre na sua conta do X nessa janela.** Ela lembra o login nas próximas vezes.
5. Pronto: o app lê seus Salvos do mais novo ao mais antigo e mostra o contador. Pode parar quando quiser.

Os 158 salvos e os temas que você já tinha (coleta de 02/12) aparecem logo na primeira vez.

## Por que agora pega os salvos antigos

A versão anterior rolava a página e lia o que aparecia na tela, por isso parava em ~80.
Esta lê a mesma lista que o site do X usa por dentro, **página por página, até o fim**, e:

- **Continua de onde parou.** Se você parar, fechar ou o X pedir uma pausa, ele guarda o ponto exato. Na próxima vez, pega os salvos novos e depois volta a cavar os antigos a partir dali, sem reler tudo.
- **Respeita as pausas do X.** Se o X disser "devagar", ele espera o tempo pedido e continua sozinho.
- **Tem plano B.** Se o X recusar os pedidos rápidos, ele passa a rolar a página como uma pessoa, mas ainda pulando direto para o ponto certo da lista.
- O botão mostra **"Continuar buscando antigos"** enquanto ainda não chegou ao fim, e "todos os salvos antigos já foram lidos ✓" quando chegar.

## O que dá para fazer no app

- **Busca instantânea** no texto, autor, links, **títulos e descrições dos artigos** linkados, texto alternativo das imagens, tweet citado e nas suas notas. Ignora acentos e acha pedaços de palavras. Use aspas para frase exata (`"juros compostos"`) e `-palavra` para excluir.
- **Pastas automáticas por tipo** (vídeos, imagens, threads, código, links…) e **por tema** (os que você já tinha). Ctrl+clique combina pastas.
- **✨ Redescobrir**: sorteia salvos antigos esquecidos e mostra o que você salvou que foi postado "neste dia" em anos anteriores.
- **Notas**: escreva por que salvou algo (botão ✎ nota). A nota entra na busca.
- **Só existem aqui**: tweets que foram apagados no X ou que saíram dos seus Salvos continuam guardados aqui, com um aviso. (Use "Reler todos os salvos", no menu ⋯, de vez em quando para atualizar essa lista.)
- **Backup completo**: imagens e vídeos em `dados\midias`, e uma cópia bruta de tudo que o X respondeu em `dados\backup-bruto`.
- **Exportar** (menu ⋯): planilha CSV, Markdown para Obsidian (um arquivo por tweet, com tags dos temas) ou JSON. Exporta o que estiver filtrado na tela.

## Sincronizar sozinho todo dia (opcional)

Dê dois cliques em `AGENDAR-TODO-DIA.bat` e escolha o horário. Todo dia uma janela do Chrome abre, pega os novos e fecha.
Para desligar: `CANCELAR-AGENDAMENTO.bat`.

## Temas com IA (opcional)

Os salvos novos ficam em "Sem tema". Duas opções:
- Mande o arquivo para o Claude no chat e peça para classificar; depois rode `python salvos.py importar-classificacao arquivo.json`.
- Ou defina a variável `ANTHROPIC_API_KEY` no Windows: o app classifica sozinho os novos ao fim de cada sincronização.

## Se algo der errado

- **A janela do Chrome abre e fecha / diz que não abriu o navegador:** feche outras janelas que o coletor tenha aberto e tente de novo. Sem Chrome, ele usa o Edge.
- **O login do X não funciona na janela do coletor:** menu ⋯ › "Entrar com código" e siga os 3 passos (copiar o `auth_token` do seu Chrome normal). Esse código é a sua sessão; fica só no seu computador.
- **Parou no meio:** é só clicar em Sincronizar de novo. Nada se perde.
- **Detalhes técnicos do que aconteceu:** `dados\coleta.log`.

## Onde ficam as coisas

```
INICIAR.bat               abre o app (duplo clique)
AGENDAR-TODO-DIA.bat      sincronização diária automática
dados\salvos.db           banco com tudo (faça backup desta pasta "dados")
dados\midias\             imagens e vídeos
dados\backup-bruto\       respostas originais do X, compactadas
dados\navegador\          perfil do Chrome do coletor (guarda seu login do X)
importar-antigos\         coleta e temas da versão anterior (importados na 1ª vez)
categorias.json           lista de temas
app\                      código
testes\                   X de mentira + teste automático do coletor
```

Tudo fica no seu computador. Nada é enviado para fora, a não ser os pedidos ao próprio X
(e, se você ligar, o texto dos tweets para o Claude classificar).
