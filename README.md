# Assistente pessoal de nutrição e finanças no Telegram

Bot de Telegram para uso pessoal: você conta, por texto, áudio ou foto, o que comeu, o treino que fez e o que gastou. Ele pergunta o que faltar, registra, compara com a meta da sua dieta e manda resumos automáticos da semana e do mês.

> **Aviso:** os números de calorias e de gasto em atividades são **estimativas**. O bot não substitui nutricionista nem médico, não cria dieta e não sugere déficit. Mudança de meta é com o seu nutricionista.

## O que faz

- **Refeições** por texto, áudio (transcrição OpenAI) ou foto (o Claude identifica os alimentos e estima a porção). **Nunca chuta**: se faltar quantidade, pergunta antes de gravar.
- **Calorias e macros:** alimento novo é pesquisado na internet (Claude Sonnet + busca web: site da marca, TACO, Open Food Facts) e vai para um cache. Kcal de rótulo informada por você passa a valer, e a versão anterior fica no histórico.
- **Dieta do nutricionista** (PDF ou foto): o bot mostra o que entendeu e só passa a usar depois de **Confirmar**. Opções da mesma refeição contam como "escolha 1". Versões antigas ficam no histórico.
- **Atividades:** gasto estimado por MET × peso, descontando o gasto de repouso (que já está na meta).
- **Peso** e evolução.
- **Finanças:** gastos e receitas com categoria automática e forma de pagamento. Uma mensagem pode registrar comida e gasto juntos ("gastei 37 no iFood numa pizza").
- **Conferência de extrato** (PDF de conta ou fatura): cruza com o que você registrou (mesmo valor, data ±1 dia) e mostra o que você esqueceu, o que está com valor diferente e o que você registrou mas não está no extrato. Um botão importa os que faltam.
- **Resumos automáticos:** domingo às 21h (nutrição da semana) e dia 1 às 8h (finanças do mês anterior). Se o servidor estiver fora do ar na hora, envia quando voltar, sem repetir.
- **O modelo interpreta, o código calcula:** somas, saldos e comparações são feitos em Python, com testes.

## Comandos

| Comando | O que faz |
|---|---|
| `/hoje` | Dia vs. meta (com atividades) |
| `/semana` | Nutrição da semana: saldo, dias que passaram, o que mais somou, ≈ kg |
| `/mes` | Finanças do mês: total, por categoria, comparação, maiores gastos, recorrentes |
| `/dieta` | Dieta vigente |
| `/peso` | Histórico; `/peso 80,5` registra |
| `/categorias` | Suas categorias |
| `/exportar` | Seus dados em CSV (refeições, atividades, finanças, peso) |
| `/desfazer` | Apaga o último registro inteiro (ou cancela a pergunta pendente) |
| `/ajuda` | Exemplos |

Também em linguagem natural: "na verdade foram 3 fatias", "foi no crédito", "o último gasto foi Mercado", "cria a categoria Pets", "renomeia Delivery para iFood", "quanto gastei com delivery esse mês comparado ao passado?", "o que eu como no almoço?".

## Do que você precisa

| Item | Onde | Custo |
|---|---|---|
| Bot do Telegram | @BotFather | grátis |
| Chave da Anthropic | console.anthropic.com | pré-pago; uso pessoal fica em poucos dólares por mês |
| Chave da OpenAI (só áudio) | platform.openai.com | centavos por mês |
| Python 3.12 | python.org | grátis |
| Servidor 24h (opcional) | Render, plano grátis | grátis |
| Banco Postgres (opcional) | Supabase, plano grátis | grátis |

## Rodar no seu computador

```bash
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt   # Windows: .\.venv\Scripts\python
cp .env.example .env                                  # Windows: Copy-Item .env.example .env
```

1. No Telegram, fale com o **@BotFather**, mande `/newbot` e cole o token em `TELEGRAM_BOT_TOKEN`.
2. Cole as chaves em `ANTHROPIC_API_KEY` e `OPENAI_API_KEY`.
3. Rode `python bot.py` e mande uma mensagem ao seu bot. Ele responde com o **seu ID**. Cole em `ALLOWED_TELEGRAM_IDS` e rode de novo. Qualquer outro ID recebe "uso restrito".

Sem `WEBHOOK_URL`, o bot usa polling e não precisa de endereço público. O banco padrão é um SQLite local (`dados.db`).

## Colocar no ar 24h (Render + Supabase, plano grátis)

1. **Supabase:** crie um projeto (de preferência na região mais próxima) e copie a connection string do **Session pooler** (o Render não tem IPv6). Use-a como `DATABASE_URL`. A conexão é validada com o certificado público do Supabase em `certs/supabase-ca.crt`. Recomendado: desligar a Data API, já que o bot fala direto com o Postgres.
2. **Render:** crie um *Web Service* a partir do seu fork, com plano grátis, build `pip install -r requirements.txt` e start `python bot.py`. Em *Environment*, cadastre `TELEGRAM_BOT_TOKEN`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `ALLOWED_TELEGRAM_IDS`, `DATABASE_URL` e, se quiser, `TIMEZONE`.
3. O Render informa o endereço público (`RENDER_EXTERNAL_URL`). O bot registra o webhook sozinho e protege a rota com um código secreto aleatório.
4. O plano grátis dorme depois de 15 min sem acesso. O bot chama a própria rota `GET /saude` a cada 10 min para continuar acordado. Como reserva, você pode cadastrar a mesma URL num serviço de ping (ex.: cron-job.org).

**Depois de publicar, não rode o bot no seu PC com o mesmo token:** o modo polling apaga o webhook e o servidor para de receber mensagens.

## Testes

```bash
python -m pytest -q
```

- Lógica, conversas, dieta, extrato, resumos e exportação rodam com o modelo simulado, sem gastar API.
- `tests/test_parsing.py` envia frases reais ao Claude Haiku e só roda se `ANTHROPIC_API_KEY` estiver definida. Custa menos de 1 centavo por rodada.

## Estrutura

```
bot.py              Telegram: comandos, PDF/foto/voz, botões, webhook, resumos agendados
core.py             fluxo de uma mensagem (sem Telegram: testável)
interpreter.py      Claude Haiku: frase -> dados estruturados
food_lookup.py      Claude Sonnet + busca web: calorias de alimento novo
diet_reader.py      Claude Sonnet: dieta em PDF/foto
statement_reader.py Haiku classifica o PDF; Sonnet lê o extrato
photo_reader.py     Claude Sonnet: foto de prato, rótulo ou dieta
transcribe.py       OpenAI: áudio -> texto
services/           nutrition, activity, finance, diet, reports, statement, schedule, export, tempo
repo/               banco (SQLAlchemy): SQLite local ou Postgres
```

## Segurança e privacidade

- **Nenhuma chave fica no código.** Tudo vem de variáveis de ambiente (`.env` local, que está no `.gitignore`, ou o painel do servidor).
- Só os IDs em `ALLOWED_TELEGRAM_IDS` são atendidos.
- O webhook exige um código secreto gerado a cada início. Mensagens repetidas pelo Telegram são ignoradas.
- Os logs não guardam o texto das mensagens, só tipo de erro e IDs.
- O texto das mensagens, PDFs, fotos e áudios são enviados à Anthropic e à OpenAI para processamento.
- **Se for oferecer o bot a outras pessoas no Brasil:** dados de saúde são sensíveis pela LGPD (art. 11). Você vai precisar de consentimento específico, aviso de transferência internacional (art. 33, as APIs ficam nos EUA), um jeito de a pessoa apagar os próprios dados e um responsável pelo tratamento. Este projeto foi feito para **uso pessoal** e não implementa isso.

## Licença

MIT. Veja `LICENSE`.
