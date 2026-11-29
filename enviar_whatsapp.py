#!/usr/bin/env python3
"""Envia o boletim do Pedal Rio ao grupo de WhatsApp (via Whapi.Cloud).

Sem LLM e sem dependências externas. Três comandos:

  preparar  Roda todas as travas e, se der para enviar, grava o marcador
            config/envio-whatsapp.json com status "enviando" (o workflow faz o
            commit/push desse marcador ANTES de enviar: é a reserva que
            garante "no máximo uma vez"). Saída: enviar=true|false.
  enviar    Reconfere as travas e faz o POST na Whapi. Atualiza o marcador.
  listar    Imprime id + nome dos grupos cujo nome contém NOME_GRUPO
            (para descobrir o ID do grupo). Nunca imprime a resposta crua.

Variáveis de ambiente:
  ENVIO_WHATSAPP    off (padrão, também se vazio/inválido) | dry | on
  WHAPI_TOKEN       token do canal (secret do GitHub)
  WHATSAPP_GROUP_ID ID do grupo, termina em @g.us (secret do GitHub)
  ULTIMA_CHANCE     "true" no último disparo do dia: se ainda não deu para
                    enviar, a execução fica vermelha
  NOME_GRUPO        filtro do comando listar
  WHAPI_BASE_URL    só para testes (padrão https://gate.whapi.cloud)
  AGORA_BRT         só para testes (ISO 8601), simula a hora atual
"""
import datetime
import json
import os
import pathlib
import sys
import urllib.error
import urllib.parse
import urllib.request
import zoneinfo

BRT = zoneinfo.ZoneInfo("America/Sao_Paulo")
RAIZ = pathlib.Path(__file__).resolve().parent
BOLETIM = RAIZ / "docs" / "boletim.json"
MARCADOR = RAIZ / "config" / "envio-whatsapp.json"
BASE = os.environ.get("WHAPI_BASE_URL", "https://gate.whapi.cloud").rstrip("/")
PREFIXO = "🚴 PEDAL RIO"
MAX_TENTATIVAS = 3
TIMEOUT = 30


class Bloqueio(Exception):
    """Motivo para NÃO enviar agora."""


def agora():
    v = os.environ.get("AGORA_BRT")
    if v:
        dt = datetime.datetime.fromisoformat(v)
        return dt if dt.tzinfo else dt.replace(tzinfo=BRT)
    return datetime.datetime.now(BRT)


def saida(chave, valor):
    linha = f"{chave}={valor}"
    destino = os.environ.get("GITHUB_OUTPUT")
    if destino:
        with open(destino, "a", encoding="utf-8") as f:
            f.write(linha + "\n")
    else:
        print("[saida]", linha)


def aviso(msg):
    print(f"::notice::{msg}")


def erro(msg):
    print(f"::error::{msg}")


def modo():
    m = os.environ.get("ENVIO_WHATSAPP", "").strip().lower()
    return m if m in ("off", "dry", "on") else "off"


def ler_marcador():
    try:
        return json.loads(MARCADOR.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None


def gravar_marcador(dados):
    dados["atualizado_em"] = agora().isoformat(timespec="seconds")
    MARCADOR.parent.mkdir(parents=True, exist_ok=True)
    tmp = MARCADOR.with_suffix(".tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(MARCADOR)


def verificar_boletim():
    """Devolve (texto, data_alvo) ou levanta Bloqueio com o motivo."""
    try:
        d = json.loads(BOLETIM.read_text(encoding="utf-8"))
    except Exception as e:  # arquivo ausente ou JSON inválido
        raise Bloqueio(f"não consegui ler docs/boletim.json ({e})")
    hoje = agora().date()
    amanha = (hoje + datetime.timedelta(days=1)).isoformat()
    if d.get("data_alvo") != amanha:
        raise Bloqueio(
            f"boletim não é o de amanhã (data_alvo={d.get('data_alvo')}, esperado {amanha}); "
            "a Routine ainda não publicou ou abortou"
        )
    if not str(d.get("gerado_em", "")).startswith(hoje.isoformat()):
        raise Bloqueio(f"boletim não foi gerado hoje (gerado_em={d.get('gerado_em')})")
    texto = d.get("texto")
    if not isinstance(texto, str) or not texto.strip():
        raise Bloqueio("campo texto vazio")
    if not texto.startswith(PREFIXO):
        raise Bloqueio(f"texto não começa com '{PREFIXO}'")
    if "NÃO POSTAR" in texto.upper() or "NAO POSTAR" in texto.upper():
        raise Bloqueio("texto marcado como NÃO POSTAR")
    if not (200 <= len(texto) <= 4000):
        raise Bloqueio(f"tamanho do texto fora do esperado ({len(texto)} caracteres)")
    return texto, d["data_alvo"]


def cmd_preparar():
    m = modo()
    if m == "off":
        aviso("ENVIO_WHATSAPP=off (ou não definido): nada será enviado.")
        saida("enviar", "false")
        return 0
    ultima = os.environ.get("ULTIMA_CHANCE", "").lower() == "true"
    try:
        texto, data_alvo = verificar_boletim()
    except Bloqueio as b:
        (erro if ultima else aviso)(f"Sem envio: {b}.")
        saida("enviar", "false")
        return 1 if ultima else 0

    marc = ler_marcador()
    tentativas = 0
    if marc and marc.get("data_alvo") == data_alvo:
        st = marc.get("status")
        if st == "enviado":
            aviso(f"Boletim de {data_alvo} já enviado ({marc.get('atualizado_em')}).")
            saida("enviar", "false")
            return 0
        if st in ("enviando", "incerto"):
            erro(
                f"Envio de {data_alvo} em estado '{st}': pode ter chegado ao grupo ou não. "
                "Confira no WhatsApp e, se não chegou, apague config/envio-whatsapp.json."
            )
            saida("enviar", "false")
            return 1
        tentativas = int(marc.get("tentativas", 0))
        if tentativas >= MAX_TENTATIVAS:
            erro(f"{tentativas} tentativas falharam para {data_alvo}; parei.")
            saida("enviar", "false")
            return 1

    if m == "dry":
        print(f"[dry] Enviaria ao grupo ({len(texto)} caracteres, data_alvo {data_alvo}):")
        print("-" * 40)
        print(texto)
        print("-" * 40)
        saida("enviar", "false")
        return 0

    gravar_marcador({"data_alvo": data_alvo, "status": "enviando", "tentativas": tentativas + 1})
    saida("enviar", "true")
    return 0


def _http(metodo, caminho, corpo=None):
    """Devolve (status_http | None, json | None, texto_curto). None = falha de rede."""
    req = urllib.request.Request(
        BASE + caminho,
        method=metodo,
        data=json.dumps(corpo).encode("utf-8") if corpo is not None else None,
        headers={
            "Authorization": f"Bearer {os.environ['WHAPI_TOKEN']}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            bruto = r.read().decode("utf-8", "replace")
            status = r.status
    except urllib.error.HTTPError as e:
        bruto = e.read().decode("utf-8", "replace")
        status = e.code
    except Exception as e:  # timeout, DNS, conexão cortada: pode ou não ter enviado
        return None, None, type(e).__name__
    try:
        dados = json.loads(bruto)
    except ValueError:
        dados = None
    return status, dados, bruto[:200]


def cmd_enviar():
    if modo() != "on":
        erro("enviar só roda com ENVIO_WHATSAPP=on.")
        return 1
    marc = ler_marcador() or {}
    try:
        texto, data_alvo = verificar_boletim()
    except Bloqueio as b:
        erro(f"Travas barraram na hora de enviar: {b}.")
        marc.update({"status": "falhou", "detalhe": f"travas: {b}"[:200]})
        gravar_marcador(marc)
        return 1
    if marc.get("data_alvo") != data_alvo or marc.get("status") != "enviando":
        erro("Marcador não está em 'enviando' para este boletim; não envio.")
        return 1
    token, grupo = os.environ.get("WHAPI_TOKEN"), os.environ.get("WHATSAPP_GROUP_ID", "").strip()
    if not token or not grupo.endswith("@g.us"):
        erro("WHAPI_TOKEN ausente ou WHATSAPP_GROUP_ID ausente/sem '@g.us'.")
        marc.update({"status": "falhou", "detalhe": "credenciais ausentes"})
        gravar_marcador(marc)
        return 1

    status, dados, curto = _http("POST", "/messages/text", {"to": grupo, "body": texto, "typing_time": 0})
    if status is None:
        erro(f"Falha de rede ({curto}): pode ter sido enviado. Confira o grupo.")
        marc.update({"status": "incerto", "detalhe": f"rede: {curto}"})
        gravar_marcador(marc)
        return 1
    if 200 <= status < 300 and not (isinstance(dados, dict) and dados.get("sent") is False):
        msg_id = None
        if isinstance(dados, dict) and isinstance(dados.get("message"), dict):
            msg_id = dados["message"].get("id")
        marc.update({"status": "enviado", "message_id": msg_id, "detalhe": f"http {status}"})
        gravar_marcador(marc)
        aviso(f"Boletim de {data_alvo} enviado (http {status}).")
        return 0
    if 400 <= status < 500:  # recusado de forma definitiva: nada foi enviado
        erro(f"Whapi recusou (http {status}): {curto}")
        marc.update({"status": "falhou", "detalhe": f"http {status}: {curto}"[:200]})
        gravar_marcador(marc)
        return 1
    erro(f"Resposta ambígua da Whapi (http {status}): {curto}. Confira o grupo.")
    marc.update({"status": "incerto", "detalhe": f"http {status}: {curto}"[:200]})
    gravar_marcador(marc)
    return 1


def cmd_listar():
    filtro = os.environ.get("NOME_GRUPO", "").strip().lower()
    if not filtro or not os.environ.get("WHAPI_TOKEN"):
        erro("Informe nome_grupo e configure o secret WHAPI_TOKEN.")
        return 1
    status, dados, curto = _http("GET", "/groups?" + urllib.parse.urlencode({"count": 500}))
    if status is None or not (200 <= status < 300):
        erro(f"GET /groups falhou (http {status}): {curto if status is None else ''}")
        return 1
    lista = dados.get("groups") if isinstance(dados, dict) else dados
    if not isinstance(lista, list):
        chaves = sorted(dados) if isinstance(dados, dict) else type(dados).__name__
        erro(f"Formato inesperado de /groups; chaves de topo: {chaves}")
        return 1
    achados = [
        (g.get("id"), g.get("name"))
        for g in lista
        if isinstance(g, dict) and filtro in str(g.get("name", "")).lower()
    ]
    print(f"{len(lista)} grupos no canal; {len(achados)} com '{filtro}' no nome:")
    for gid, nome in achados:
        print(f"  {gid}  |  {nome}")
    return 0 if achados else 1


if __name__ == "__main__":
    cmds = {"preparar": cmd_preparar, "enviar": cmd_enviar, "listar": cmd_listar}
    if len(sys.argv) != 2 or sys.argv[1] not in cmds:
        print("uso: enviar_whatsapp.py preparar|enviar|listar", file=sys.stderr)
        sys.exit(2)
    sys.exit(cmds[sys.argv[1]]())
