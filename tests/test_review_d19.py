"""
Regressions-Tests zur Log-Durchsicht vom 28.11. bis 01.12.2026:

  1. Grok fiel beim Wochen-Job kurz aus (HTTP 429) – das Ersatz-Modell schrieb
     beide Dossiers, schlecht (fremdsprachiges Wort, erfundene Inhalte). Die
     Dossier-Aufrufe sperren das Ersatz-Modell jetzt; bei Ausfall bleibt das
     alte Dossier stehen.
  2. Prüf-Netz „✍️ Nur meine Worte“ lief durch den Umformulierer („nicht
     wörtlich“) – beim Sub kamen Zusätze und ein falscher Zeitbezug an. Jetzt
     wird nur in die direkte Anrede gestellt und gegen ihren Wortlaut geprüft;
     sonst geht ihr Text wörtlich raus. „✅ So senden“ schickt den gezeigten Text.
  3. Die Dom-Seite änderte die Einsätze einer laufenden Wette per Nachricht –
     gespeichert blieb die alte Abmachung, das Urteil hätte sie genannt.
  4. Der Kombi-Impuls machte den Einsatz der offenen Wette zum Tagesvorschlag.

Alle Beispiele sind erfunden (Muster, keine Live-Inhalte).

    python3 tests/test_review_d19.py
"""
import asyncio
import inspect
import json
import os
import random
import sys
import tempfile
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import stubs  # noqa: E402

stubs.aktivieren()

from bot import config  # noqa: E402

config.DOMINA_CHAT_ID = "111"
config.SKLAVE_CHAT_ID = "222"
config.STATE_FILE = os.path.join(tempfile.mkdtemp(), "state.json")

from bot.handlers import domina, dossier  # noqa: E402
from bot.handlers.waehrung import wette_annahme  # noqa: E402
from bot.scheduler import schablonen, tiny_task  # noqa: E402
from bot.services import grok, limits_check, telegram_helper  # noqa: E402


# --------------------------------------------------------------------------
# 1 – Dossiers nie vom Ersatz-Modell
# --------------------------------------------------------------------------

class _StatusFehler(Exception):
    """Ersatz für httpx.HTTPStatusError (httpx ist in den Tests gestubbt)."""
    def __init__(self, code):
        super().__init__(str(code))
        self.response = MagicMock(status_code=code)


class _NetzFehler(Exception):
    pass


async def test_ersatz_modell_sperrbar():
    with patch.object(grok.httpx, "HTTPStatusError", _StatusFehler), \
         patch.object(grok.httpx, "TransportError", _NetzFehler), \
         patch.object(grok, "_post_chat", AsyncMock(side_effect=_StatusFehler(429))), \
         patch.object(grok.asyncio, "sleep", AsyncMock()), \
         patch.object(grok, "_try_fallback", AsyncMock(return_value="ersatz")) as fb:
        # Standard: Ersatz-Modell springt ein
        assert await grok.simple("x") == "ersatz"
        assert fb.await_count == 1
        # gesperrt: Fehler fliegt durch, Ersatz wird nicht gefragt
        try:
            await grok.simple("x", fallback=False)
            raise AssertionError("Fehler erwartet")
        except _StatusFehler:
            pass
        assert fb.await_count == 1


def test_dossier_nutzt_die_sperre():
    quelle = inspect.getsource(dossier)
    assert quelle.count("fallback=False") >= 2, "beide Dossier-Synthesen ohne Ersatz-Modell"


# --------------------------------------------------------------------------
# 2 – „Nur meine Worte“ und „So senden“
# --------------------------------------------------------------------------

QUELLE = "Sag ihm bitte, wenn er es schafft, darf er mir morgen die Füße massieren."
TREU = "Wenn du es schaffst, darfst du mir morgen die Füße massieren."
AUSGESCHMUECKT = "Wenn du es schaffst, darfst du mir heute ganz langsam und genüsslich die Füße massieren."


async def test_wortgetreu_treu():
    with patch.object(grok, "simple", AsyncMock(return_value=TREU)) as s:
        assert await domina._wortgetreu_umstellen(QUELLE) == TREU
        assert s.await_count == 1


async def test_wortgetreu_zweiter_versuch():
    with patch.object(grok, "simple", AsyncMock(side_effect=[AUSGESCHMUECKT, TREU])) as s:
        assert await domina._wortgetreu_umstellen(QUELLE) == TREU
        # zweiter Versuch bekommt den Hinweis, was zu viel war
        assert "heute" in s.await_args_list[1].args[0][0]


async def test_wortgetreu_ohne_auftrag_an_coach():
    stehen_gelassen = "Sag ihm bitte, wenn du es schaffst, darfst du mir morgen die Füße massieren."
    with patch.object(grok, "simple", AsyncMock(side_effect=[stehen_gelassen, TREU])) as s:
        assert await domina._wortgetreu_umstellen(QUELLE) == TREU
        assert "Auftrag an den Coach" in s.await_args_list[1].args[0][0]
    assert domina._AUFTRAG_AN_COACH_RE.search("Schick ihm noch schnell das hier")
    assert not domina._AUFTRAG_AN_COACH_RE.search(TREU)
    # dritte Person bleibt stehen → zweiter Versuch
    with patch.object(grok, "simple", AsyncMock(side_effect=[
            "Er soll morgen die Füße massieren.", "Du sollst mir morgen die Füße massieren."])):
        assert await domina._wortgetreu_umstellen("Sag ihm, er soll mir morgen die Füße massieren.") \
            == "Du sollst mir morgen die Füße massieren."


async def test_wortgetreu_sonst_ihr_text():
    with patch.object(grok, "simple", AsyncMock(return_value=AUSGESCHMUECKT)):
        assert await domina._wortgetreu_umstellen(QUELLE) == QUELLE
    with patch.object(grok, "simple", AsyncMock(side_effect=RuntimeError("weg"))):
        assert await domina._wortgetreu_umstellen(QUELLE) == QUELLE


async def test_so_senden_schickt_gezeigten_text():
    msg = MagicMock()
    msg.reply_text = AsyncMock()
    gezeigt = "Wenn du es schaffst, darfst du mir morgen die Füße massieren."
    with patch.object(limits_check, "verletzungen", AsyncMock(return_value=[])), \
         patch.object(grok, "simple", AsyncMock(return_value="ANDERS")) as s, \
         patch.object(telegram_helper, "send_sklave", AsyncMock()) as send:
        ok = await domina._sende_sprachnachricht_an_sklaven(MagicMock(), MagicMock(), gezeigt,
                                                             msg=msg, modus="wie_gezeigt")
    assert ok and s.await_count == 0
    assert send.await_args.args[1] == gezeigt


def test_netz_knoepfe_verdrahtet():
    quelle = inspect.getsource(domina.callback_sn_netz)
    assert 'modus="wie_gezeigt" if action == "ok" else "wortgetreu"' in quelle
    assert "_wette_nachtragen(context.bot, quelltext)" in quelle
    assert "_wette_nachtragen(context.bot, text)" in inspect.getsource(domina)


# --------------------------------------------------------------------------
# 3 – Wett-Nachtrag
# --------------------------------------------------------------------------

def _profil(status="laeuft"):
    return {"herrin_wette": {
        "kennung": "abc", "status": status,
        "idee": "Er wettet, dass er morgen pünktlich ist. Schafft er es, bekommt er eine Massage; "
                "sonst putzt er das Bad.",
        "ansage": "Du wettest, dass du morgen pünktlich bist. Schaffst du es, massiere ich dich; "
                  "sonst putzt du das Bad."}}


async def test_wette_nachtrag():
    neu = {"geaendert": True,
           "idee": "Er wettet, dass er morgen pünktlich ist. Schafft er es, darf er mit dir baden; "
                   "sonst putzt er das Bad.",
           "ansage": "Du wettest, dass du morgen pünktlich bist. Schaffst du es, darfst du mit mir "
                     "baden; sonst putzt du das Bad."}
    gespeichert = {}

    async def patch_felder(rolle, felder):
        gespeichert.update(felder)

    with patch.object(wette_annahme.qdrant, "get_user_profile", AsyncMock(return_value=_profil())), \
         patch.object(wette_annahme.qdrant, "patch_profile_fields", AsyncMock(side_effect=patch_felder)), \
         patch.object(grok, "simple", AsyncMock(return_value=json.dumps(neu))) as s, \
         patch.object(telegram_helper, "send_domina", AsyncMock()) as dom:
        assert await wette_annahme.wette_nachtrag(None, "Ändere die Wette: wenn er es schafft, baden wir.")
    w = gespeichert["herrin_wette"]
    assert w["idee"] == neu["idee"] and w["ansage"] == neu["ansage"]
    assert "Massage" in w["idee_vorher"] and w["status"] == "laeuft"
    assert s.await_args.kwargs.get("fallback") is False
    assert dom.await_count == 1


async def test_wette_nachtrag_greift_nur_bei_bezug():
    with patch.object(wette_annahme.qdrant, "get_user_profile", AsyncMock(return_value=_profil())), \
         patch.object(grok, "simple", AsyncMock()) as s:
        # kein Bezug auf die Wette → kein LLM-Aufruf
        assert not await wette_annahme.wette_nachtrag(None, "Sag ihm, ich komme später.")
        assert s.await_count == 0
    with patch.object(wette_annahme.qdrant, "get_user_profile",
                      AsyncMock(return_value=_profil("entschieden"))), \
         patch.object(grok, "simple", AsyncMock()) as s:
        # entschiedene Wette bleibt, wie sie war
        assert not await wette_annahme.wette_nachtrag(None, "Ändere die Wette.")
        assert s.await_count == 0
    with patch.object(wette_annahme.qdrant, "get_user_profile", AsyncMock(return_value=_profil())), \
         patch.object(wette_annahme.qdrant, "patch_profile_fields", AsyncMock()) as p, \
         patch.object(grok, "simple", AsyncMock(return_value='{"geaendert": false}')):
        # Nachricht nennt die Wette, ändert sie aber nicht
        assert not await wette_annahme.wette_nachtrag(None, "Wie läuft die Wette?")
        assert p.await_count == 0


# --------------------------------------------------------------------------
# 4 – Kombi-Impuls verschenkt keinen Wett-Einsatz
# --------------------------------------------------------------------------

EINSATZ = "nach dem Essen Facesitting, danach Strapon"
VORLIEBEN = [EINSATZ, "Spucken", "beim Kochen Plug tragen", "Fesseln am Bett"]
WETTE = ["Verliert er, setzt du dich auf sein Gesicht und nimmst ihn danach mit dem Strapon."]


def test_kombi_ohne_wetteinsatz():
    random.seed(1)
    for _ in range(200):
        wahl = schablonen._kombi_vorlieben_wahl(VORLIEBEN, wett_texte=WETTE)
        assert wahl and EINSATZ not in wahl
    # ohne Wette darf die Zeile weiter drankommen
    assert any(EINSATZ in (schablonen._kombi_vorlieben_wahl(VORLIEBEN) or []) for _ in range(200))
    # bleibt nur eine Zeile übrig: heute keine Kombi statt Rückfall auf die volle Liste
    assert schablonen._kombi_vorlieben_wahl([EINSATZ, "Spucken"], wett_texte=WETTE) is None


def test_offene_wett_texte():
    assert tiny_task._offene_wett_texte(_profil()) and not tiny_task._offene_wett_texte(_profil("entschieden"))
    assert "wett_texte=_offene_wett_texte(sklave_profile)" in inspect.getsource(tiny_task)


def main():
    for fn in (test_dossier_nutzt_die_sperre, test_netz_knoepfe_verdrahtet, test_kombi_ohne_wetteinsatz,
               test_offene_wett_texte):
        fn()
        print(f"✅ {fn.__name__}")
    for coro in (test_ersatz_modell_sperrbar, test_wortgetreu_treu, test_wortgetreu_zweiter_versuch,
                 test_wortgetreu_ohne_auftrag_an_coach, test_wortgetreu_sonst_ihr_text, test_so_senden_schickt_gezeigten_text,
                 test_wette_nachtrag, test_wette_nachtrag_greift_nur_bei_bezug):
        asyncio.run(coro())
        print(f"✅ {coro.__name__}")
    print("\nAlle Tests zur Log-Durchsicht vom 28.11.–01.12.2026 grün.")


if __name__ == "__main__":
    main()
