# Envio automático do boletim ao WhatsApp (WAHA no seu computador)

Roda no Windows com Docker Desktop. A cada noite, às 21h45 (e de novo às 22h30 se
precisar), um pequeno programa lê o boletim publicado no GitHub, confere as travas e
posta no grupo pelo WAHA. Sem LLM. **Não testei nada disso em Windows nem com o WAHA
real**: só com um WAHA simulado. Por isso, o primeiro teste é sempre no grupo-teste.

## Arquivos (todos na pasta `C:\pedal-rio-waha`)

| Arquivo | O que é |
|---|---|
| `.env` | Chave do WAHA, senha do painel e interruptor. **Segredo: nunca no GitHub, nunca no chat.** |
| `docker-compose.yml` | Sobe o WAHA (sempre ligado) e define o programa de envio |
| `enviador.py`, `Dockerfile` | O programa de envio |
| `sessions\` | Sessão do WhatsApp (criada pelo WAHA). Não apague |
| `dados\envio.log` | Histórico: o que foi enviado ou barrado, e por quê |
| `dados\envio-whatsapp.json` | Marcador: garante no máximo um envio por boletim |

## Instalação (uma vez)

1. Extraia este zip em `C:\pedal-rio-waha`, substituindo o `docker-compose.yml`. Seu `.env` e a pasta `sessions` ficam como estão.
2. No PowerShell:
   ```powershell
   cd C:\pedal-rio-waha
   docker compose up -d
   ```
3. Descubra o ID do grupo-teste (troque `teste` por parte do nome do grupo; a primeira vez demora, pois monta o programa):
   ```powershell
   docker compose run --rm -e NOME_GRUPO=teste enviador python enviador.py listar
   ```
   Aparece algo como `120363...@g.us | Nome do grupo`. Se der erro de formato, me mande o texto do erro.
4. Abra `notepad .env` e acrescente estas duas linhas (ID completo, com `@g.us`):
   ```
   WHATSAPP_GROUP_ID=120363xxxxxxxxxxxx@g.us
   ENVIO_WHATSAPP=dry
   ```
5. Teste a seco depois das 21h20 (o boletim de amanhã só existe depois que a Routine publica). Mostra o texto na tela, sem enviar:
   ```powershell
   docker compose run --rm enviador
   ```
   Se disser "boletim não é o de amanhã", a Routine ainda não publicou.
6. Teste real no grupo-teste: troque a linha para `ENVIO_WHATSAPP=on` no `.env` e rode o mesmo comando. Depois confira se a mensagem chegou ao grupo. Rodar de novo no mesmo dia **não** reenvia.

## Agendamento (depois do teste real)

No PowerShell:
```powershell
schtasks /Create /TN "PedalRio Envio 21h45" /SC DAILY /ST 21:45 /TR "cmd /c cd /d C:\pedal-rio-waha && docker compose run --rm enviador"
schtasks /Create /TN "PedalRio Envio 22h30" /SC DAILY /ST 22:30 /TR "cmd /c cd /d C:\pedal-rio-waha && docker compose run --rm -e ULTIMA_CHANCE=true enviador"
```
Confira que o relógio do Windows está no horário de Brasília. O computador precisa estar **ligado, com o seu usuário logado e o Docker Desktop aberto** nesses horários.

Para trocar para o grupo real: ajuste `WHATSAPP_GROUP_ID` no `.env` (mesmo comando `listar` com o nome do grupo real).

## Interruptor

No `.env`: `ENVIO_WHATSAPP=off` desliga tudo, `dry` só mostra o texto, `on` envia.

## Se algo der errado

- **Não há aviso por e-mail.** Veja `dados\envio.log` ou a coluna "Último resultado" no Agendador de Tarefas (0x0 = ok, 0x1 = não enviou).
- O marcador `dados\envio-whatsapp.json` tem o `status` do dia:
  - `enviado`: ok.
  - `falhou`: nada foi enviado (WAHA fora do ar, recusa). Tenta de novo no próximo disparo, até 3 vezes.
  - `enviando` ou `incerto`: **pode ter chegado ao grupo.** Confira no WhatsApp. Se não chegou, apague o arquivo `envio-whatsapp.json` e rode de novo. O programa nunca reenvia sozinho nesse estado.
- Sessão caiu (painel mostra fora de WORKING): abra http://localhost:3000 e escaneie o QR de novo.
- Abra o WhatsApp no celular do chip de vez em quando. A Whapi avisou de um limite de 14 dias; vale presumir o mesmo aqui, mas não confirmei no WAHA.
- Se o computador dormir ou estiver sem internet às 21h45, o boletim não sai: cole à mão, como hoje.

## Travas (o envio só acontece se TODAS passarem)

O boletim é o de amanhã (`data_alvo`), foi gerado hoje, o texto começa com "🚴 PEDAL RIO", não contém "NÃO POSTAR" e tem entre 200 e 4000 caracteres. As travas **não detectam erro de conteúdo** (vento invertido, veredito contraditório): isso só você pega lendo.
