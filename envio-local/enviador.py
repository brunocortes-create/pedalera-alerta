#!/usr/bin/env python3
"""Envia o boletim do Pedal Rio ao grupo de WhatsApp pelo WAHA local.

Roda no computador do Bruno (Docker). Sem dependências externas e sem LLM.
Lê o boletim publicado no GitHub, aplica as travas e posta no WAHA.

Comandos:
  enviar   Roda as travas e envia (respeitando ENVIO_WHATSAPP). Padrão.
  listar   Mostra id | nome dos grupos cujo nome contém NOME_GRUPO.

Variáveis de ambiente:
  ENVIO_WHATSAPP     off (padrão; também se vazio/inválido) | dry | on
  WAHA_URL           padrão http://waha:3000
  WAHA_API_KEY       chave do WAHA (header X-Api-Key)
  WAHA_SESSION       padrão default
  WHATSAPP_GROUP_ID  ID do grupo, termina em @g.us
  ULTIMA_CHANCE      "true" no último disparo do dia (só muda o código de saída)
  HEALTHCHECK_URL    URL de ping do healthchecks.io (opcional). Sucesso = ping normal;
                     falha = ping /fail. Se nenhum ping chegar no prazo, o monitor avisa.
  NOME_GRUPO         filtro do comando listar
  DATA_DIR           padrão /data (marcador e log)
  BOLETIM_URL        padrão: docs/boletim.json da main (aceita file:// nos testes)
  AGORA_BRT          só para testes (ISO 8601)
"""
import datetime
import json
import os
import pathlib
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request

try:
    import zoneinfo
    BRT = zoneinfo.ZoneInfo("America/Sao_Paulo")
except Exception:  # sem tzdata: o Brasil não tem horário de verão desde 2019
    BRT = datetime.timezone(datetime.timedelta(hours=-3))

DATA = pathlib.Path(os.environ.get("DATA_DIR", "/data"))
MARCADOR = DATA / "envio-whatsapp.json"
LOG = DATA / "envio.log"
BOLETIM_URL = os.environ.get(
    "BOLETIM_URL",
    "https://raw.githubusercontent.com/brunocortes-create/pedalera-alerta/main/docs/boletim.json",
)
WAHA = os.environ.get("WAHA_URL", "http://waha:3000").rstrip("/")
SESSAO = os.environ.get("WAHA_SESSION", "default")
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


def log(msg):
    linha = f"{agora().isoformat(timespec='seconds')} {msg}"
    print(linha, flush=True)
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(linha + "\n")
    except OSError:
        pass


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


def baixar_boletim():
    url = BOLETIM_URL
    if url.startswith("http"):
        url += ("&" if "?" in url else "?") + "t=" + str(int(agora().timestamp()))
    req = urllib.request.Request(url, headers={"User-Agent": "pedal-rio-envio-local"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.loads(r.read().decode("utf-8"))


def verificar_boletim():
    """Devolve (texto, data_alvo) ou levanta Bloqueio com o motivo."""
    try:
        d = baixar_boletim()
    except Exception as e:
        raise Bloqueio(f"não consegui baixar/ler o boletim ({type(e).__name__})")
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


def _http(metodo, caminho, corpo=None):
    """Devolve (status | None, json | None, texto_curto, definitivamente_nao_enviou)."""
    req = urllib.request.Request(
        WAHA + caminho,
        method=metodo,
        data=json.dumps(corpo).encode("utf-8") if corpo is not None else None,
        headers={
            "X-Api-Key": os.environ.get("WAHA_API_KEY", ""),
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            bruto, status = r.read().decode("utf-8", "replace"), r.status
    except urllib.error.HTTPError as e:
        bruto, status = e.read().decode("utf-8", "replace"), e.code
    except Exception as e:
        # Recusou a conexão ou o nome não resolveu: o WAHA nem recebeu o pedido.
        causa = getattr(e, "reason", e)
        nao_enviou = isinstance(causa, (ConnectionRefusedError, socket.gaierror))
        return None, None, type(causa).__name__, nao_enviou
    try:
        dados = json.loads(bruto)
    except ValueError:
        dados = None
    return status, dados, bruto[:200], False


def _id_mensagem(dados):
    try:
        i = dados.get("id")
        if isinstance(i, dict):
            i = i.get("_serialized") or i.get("id")
        return str(i) if i else None
    except AttributeError:
        return None


def _ping(ok, msg=""):
    """Avisa o monitor externo (healthchecks.io). Erro aqui nunca derruba o envio.

    Nunca registra a URL no log: ela contém o identificador do monitor.
    """
    url = os.environ.get("HEALTHCHECK_URL", "").strip().rstrip("/")
    if not url.startswith(("https://", "http://")):
        return
    alvo = url if ok else url + "/fail"
    req = urllib.request.Request(
        alvo,
        method="POST",
        data=msg[:500].encode("utf-8"),
        headers={"Content-Type": "text/plain; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10):
            pass
    except Exception as e:
        log(f"Aviso: não consegui avisar o monitor ({type(getattr(e, 'reason', e)).__name__}).")


def cmd_enviar():
    m = modo()
    if m == "off":
        log("ENVIO_WHATSAPP=off (ou não definido): nada enviado.")
        return 0
    ultima = os.environ.get("ULTIMA_CHANCE", "").lower() == "true"
    try:
        texto, data_alvo = verificar_boletim()
    except Bloqueio as b:
        log(f"Sem envio: {b}.")
        if ultima:
            _ping(False, f"Sem envio no último disparo: {b}")
        return 1 if ultima else 0

    marc = ler_marcador()
    tentativas = 0
    if marc and marc.get("data_alvo") == data_alvo:
        st = marc.get("status")
        if st == "enviado":
            log(f"Boletim de {data_alvo} já enviado ({marc.get('atualizado_em')}).")
            _ping(True, f"Boletim de {data_alvo} já enviado.")
            return 0
        if st in ("enviando", "incerto"):
            log(
                f"ATENÇÃO: envio de {data_alvo} em estado '{st}': pode ter chegado ao grupo ou não. "
                f"Confira no WhatsApp; se não chegou, apague {MARCADOR.name} da pasta dados."
            )
            _ping(False, f"Envio de {data_alvo} em estado '{st}': confira o grupo.")
            return 1
        tentativas = int(marc.get("tentativas", 0))
        if tentativas >= MAX_TENTATIVAS:
            log(f"{tentativas} tentativas falharam para {data_alvo}; parei.")
            _ping(False, f"{tentativas} tentativas falharam para {data_alvo}.")
            return 1

    if m == "dry":
        print(f"[dry] Enviaria ao grupo ({len(texto)} caracteres, data_alvo {data_alvo}):")
        print("-" * 40)
        print(texto)
        print("-" * 40)
        return 0

    grupo = os.environ.get("WHATSAPP_GROUP_ID", "").strip()
    if not os.environ.get("WAHA_API_KEY") or not grupo.endswith("@g.us"):
        log("WAHA_API_KEY ausente ou WHATSAPP_GROUP_ID ausente/sem '@g.us'.")
        _ping(False, "Configuração incompleta: WAHA_API_KEY ou WHATSAPP_GROUP_ID.")
        return 1

    # Reserva local ANTES do envio: se o processo morrer no meio, não reenvia.
    marc = {"data_alvo": data_alvo, "status": "enviando", "tentativas": tentativas + 1}
    gravar_marcador(marc)
    status, dados, curto, nao_enviou = _http(
        "POST", "/api/sendText", {"session": SESSAO, "chatId": grupo, "text": texto}
    )
    if status is None:
        if nao_enviou:
            log(f"WAHA inacessível ({curto}); nada foi enviado. Tentará de novo no próximo disparo.")
            marc.update({"status": "falhou", "detalhe": f"waha inacessível: {curto}"})
            gravar_marcador(marc)
            _ping(False, f"WAHA inacessível ({curto}). Nada foi enviado.")
            return 1
        log(f"Falha de rede ({curto}): pode ter sido enviado. Confira o grupo.")
        marc.update({"status": "incerto", "detalhe": f"rede: {curto}"})
        gravar_marcador(marc)
        _ping(False, f"Falha de rede ({curto}): pode ter sido enviado. Confira o grupo.")
        return 1
    if 200 <= status < 300 and not (isinstance(dados, dict) and dados.get("sent") is False):
        marc.update({"status": "enviado", "message_id": _id_mensagem(dados), "detalhe": f"http {status}"})
        gravar_marcador(marc)
        log(f"Boletim de {data_alvo} enviado (http {status}).")
        _ping(True, f"Boletim de {data_alvo} enviado (http {status}).")
        return 0
    if 400 <= status < 500:
        log(f"WAHA recusou (http {status}): {curto}")
        marc.update({"status": "falhou", "detalhe": f"http {status}: {curto}"[:200]})
        gravar_marcador(marc)
        _ping(False, f"WAHA recusou (http {status}): {curto}")
        return 1
    log(f"Resposta ambígua do WAHA (http {status}): {curto}. Confira o grupo.")
    marc.update({"status": "incerto", "detalhe": f"http {status}: {curto}"[:200]})
    gravar_marcador(marc)
    _ping(False, f"Resposta ambígua do WAHA (http {status}): {curto}. Confira o grupo.")
    return 1


def cmd_listar():
    filtro = os.environ.get("NOME_GRUPO", "").strip().lower()
    if not filtro or not os.environ.get("WAHA_API_KEY"):
        print("Informe NOME_GRUPO e WAHA_API_KEY.")
        return 1
    q = urllib.parse.urlencode({"exclude": "participants", "limit": 200})
    status, dados, curto, _ = _http("GET", f"/api/{SESSAO}/groups?{q}")
    if status is None or not (200 <= status < 300):
        print(f"GET groups falhou (http {status}) {curto if status is None else ''}")
        return 1
    if isinstance(dados, dict):  # alguns motores devolvem {id: {...}} ou {"groups": [...]}
        lista = dados.get("groups") if isinstance(dados.get("groups"), list) else list(dados.values())
    else:
        lista = dados
    if not isinstance(lista, list):
        print("Formato inesperado da resposta de grupos.")
        return 1

    def nome(g):
        return str(g.get("subject") or g.get("name") or "")

    def gid(g):
        i = g.get("id")
        return i.get("_serialized") if isinstance(i, dict) else i

    achados = [(gid(g), nome(g)) for g in lista if isinstance(g, dict) and filtro in nome(g).lower()]
    print(f"{len(lista)} grupos; {len(achados)} com '{filtro}' no nome:")
    for i, n in achados:
        print(f"  {i}  |  {n}")
    return 0 if achados else 1


if __name__ == "__main__":
    cmds = {"enviar": cmd_enviar, "listar": cmd_listar}
    c = sys.argv[1] if len(sys.argv) > 1 else "enviar"
    if c not in cmds:
        print("uso: enviador.py enviar|listar", file=sys.stderr)
        sys.exit(2)
    sys.exit(cmds[c]())
