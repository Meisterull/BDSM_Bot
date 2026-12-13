"""
Regressions-Tests zur Log-Durchsicht vom 01.12. bis 03.12.2026:

  1. Eine Haltungsangabe mit Füßen („Füße auseinander“) traf eine Fuß-Grenze –
     der Vorschlag wurde verworfen und neu erzeugt. Füße als Stellung sind
     jetzt kein Treffer mehr; Fußspiel bleibt einer.
  2. Bei guter Stimmung riet der Hinweis an die Domina zur Schonung, der
     Tagesvorschlag kurz danach zum Gegenteil; beide übernahmen den Knopftext
     wörtlich. Der Hinweis folgt jetzt derselben Intensitäts-Regel und wird
     neu geschrieben, wenn er die Antwort im Wortlaut wiederholt.
  3. Eine geplante Nachricht ging verloren, weil beim Versand kurz keine
     Verbindung zu Telegram zustande kam – der Versand gab sofort auf. Jetzt
     wird wiederholt, aber nur, wenn die Anfrage nachweislich nie ankam.

Alle Beispiele sind erfunden (Muster, keine Live-Inhalte).

    python3 tests/test_review_d20.py
"""
import asyncio
import inspect
import os
import sys
import tempfile
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import stubs  # noqa: E402

stubs.aktivieren()

from bot import config  # noqa: E402

config.DOMINA_CHAT_ID = "111"
config.SKLAVE_CHAT_ID = "222"
config.STATE_FILE = os.path.join(tempfile.mkdtemp(), "state.json")

from bot.handlers import stimmung as st  # noqa: E402
from bot.prompts import followup as fp  # noqa: E402
from bot.services import limits_check as lc  # noqa: E402
from bot.services import telegram_request as tr  # noqa: E402


# --------------------------------------------------------------------------
# 1 – Füße als Stellung sind kein Fußspiel
# --------------------------------------------------------------------------

def _trifft(text: str, grenze: str = "Fußanbetung") -> bool:
    return bool(lc._prufe_liste(lc._normalisiere(text), [grenze], "domina_grenze"))


def test_fuesse_als_haltung():
    for t in ("Er kniet am Sofa, Hände hinter dem Kopf, Füße auseinander.",
              "Füße schulterbreit, Blick zum Boden.",
              "Er steht an der Tür, Füße fest auf dem Boden.",
              "Feet apart, hands behind your back."):
        assert not _trifft(t), t
    for t in ("Er massiert dir die Füße, bis du genug hast.",
              "Füße zusammen – und danach küsst er deine Zehen.",
              "Er küsst deine Füße."):
        assert _trifft(t), t


# --------------------------------------------------------------------------
# 2 – Stimmungs-Hinweis: Intensität wie im Vorschlag, Antwort nicht im Wortlaut
# --------------------------------------------------------------------------

def test_hinweis_intensitaet_verdrahtet():
    assert "Schonung" in fp.STIMMUNG_HINWEIS_INTENSITAET
    quelle = inspect.getsource(st._antwort_verarbeiten)
    assert "STIMMUNG_HINWEIS_INTENSITAET" in quelle
    assert "system, antwort, vorherige)" in quelle
    assert "Wortlaut" in fp.STIMMUNG_BEIM_GESAGTEN


def test_zitiert_antwort():
    assert st._zitiert_antwort("Er ist gerade leicht bewölkt drauf.", "Leicht bewölkt")
    assert not st._zitiert_antwort("Er klingt ein bisschen gedämpft.", "Leicht bewölkt")
    # ein einzelnes Wort aufzugreifen ist erlaubt
    assert not st._zitiert_antwort("Er ist müde, lass ihn heute in Ruhe.", "Müde")


async def test_hinweis_ohne_wortlaut():
    zitat = "Er ist leicht bewölkt drauf. Lass ihn heute in Ruhe."
    eigen = "Er klingt ein bisschen gedämpft. Lass ihn heute in Ruhe."
    mock = AsyncMock(side_effect=[zitat, eigen])
    with patch.object(st.grok, "simple", mock):
        aus = await st._hinweis_an_dom("DATEN", "SYSTEM", "Leicht bewölkt")
    assert aus == eigen, aus
    assert "im Wortlaut" in mock.await_args_list[1].kwargs["system"]
    # ohne Antwort-Angabe: kein Wortlaut-Netz (alter Aufruf bleibt gültig)
    mock = AsyncMock(return_value=zitat)
    with patch.object(st.grok, "simple", mock):
        assert await st._hinweis_an_dom("DATEN", "SYSTEM") == zitat
    assert mock.await_count == 1
    # ein zweiter Versuch, der sie in der dritten Person anspricht, verliert gegen den ersten –
    # aus dem fällt seit D24 (07.12.2026) der Satz, der nur die Antwort wiederholt
    dritte = "Er klingt gedämpft. Vielleicht lässt sie ihn still liegen."
    mock = AsyncMock(side_effect=[zitat, dritte])
    with patch.object(st.grok, "simple", mock):
        assert await st._hinweis_an_dom("DATEN", "SYSTEM", "Leicht bewölkt") == "Lass ihn heute in Ruhe."


# --------------------------------------------------------------------------
# 3 – Versand wiederholen, wenn die Verbindung nie zustande kam
# --------------------------------------------------------------------------

class _KeineVerbindung(Exception):
    """Ersatz für httpx.ConnectError (httpx ist in den Tests gestubbt)."""


class _AufbauZuLangsam(Exception):
    """Ersatz für httpx.ConnectTimeout."""


class _LeseTimeout(Exception):
    """Ersatz für httpx.ReadTimeout – hier kann die Nachricht angekommen sein."""


def _verpackt(ursache: Exception) -> Exception:
    """So reicht PTB den Fehler hoch: eigener Fehler, Original als Ursache."""
    try:
        raise RuntimeError("NetworkError") from ursache
    except RuntimeError as e:
        return e


def _httpx_ersatz():
    return (patch.object(tr.httpx, "ConnectError", _KeineVerbindung),
            patch.object(tr.httpx, "ConnectTimeout", _AufbauZuLangsam))


def test_nie_gesendet():
    a, b = _httpx_ersatz()
    with a, b:
        assert tr.nie_gesendet(_verpackt(_KeineVerbindung()))
        assert tr.nie_gesendet(_verpackt(_AufbauZuLangsam()))
        assert not tr.nie_gesendet(_verpackt(_LeseTimeout()))
        assert not tr.nie_gesendet(RuntimeError("ohne Ursache"))


async def _lauf(fehler: list) -> tuple:
    """(Ergebnis oder Fehler, Zahl der Aufrufe, eingelegte Pausen)"""
    rest, aufrufe, pausen = list(fehler), [], []

    async def aufruf():
        aufrufe.append(1)
        if rest:
            raise rest.pop(0)
        return "zugestellt"

    async def schlaf(sekunden):
        pausen.append(sekunden)

    a, b = _httpx_ersatz()
    with a, b:
        try:
            aus = await tr.mit_verbindungs_retry(aufruf, pausen=(2.0, 6.0), schlaf=schlaf)
        except Exception as e:
            aus = e
    return aus, len(aufrufe), pausen


async def test_versand_wird_wiederholt():
    # ohne Fehler: ein Aufruf, keine Pause
    assert await _lauf([]) == ("zugestellt", 1, [])
    # Verbindung kam nicht zustande → nach der Pause noch einmal
    assert await _lauf([_verpackt(_KeineVerbindung())]) == ("zugestellt", 2, [2.0])
    assert await _lauf([_verpackt(_KeineVerbindung()), _verpackt(_AufbauZuLangsam())]) == ("zugestellt", 3, [2.0, 6.0])
    # bleibt Telegram weg, geht der letzte Fehler nach oben (der Job meldet ihn wie bisher)
    letzter = _verpackt(_KeineVerbindung())
    aus, aufrufe, pausen = await _lauf([_verpackt(_KeineVerbindung()), _verpackt(_KeineVerbindung()), letzter])
    assert aus is letzter and aufrufe == 3 and pausen == [2.0, 6.0]
    # Lese-Timeout: die Nachricht kann angekommen sein → KEIN zweiter Versand
    timeout = _verpackt(_LeseTimeout())
    aus, aufrufe, pausen = await _lauf([timeout])
    assert aus is timeout and aufrufe == 1 and pausen == []


def test_request_verdrahtet():
    with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "bot", "app", "lebenszyklus.py"), encoding="utf-8") as f:
        quelle = f.read()
    assert ".request(telegram_request.request_mit_retry(" in quelle
    # Zeitgrenzen stehen am Request-Objekt – am Builder würde PTB den Start verweigern
    assert "connect_timeout=10, read_timeout=20, write_timeout=20" in quelle
    assert ".connect_timeout(" not in quelle and ".read_timeout(" not in quelle


def main():
    for fn in (test_fuesse_als_haltung, test_hinweis_intensitaet_verdrahtet, test_zitiert_antwort,
               test_nie_gesendet, test_request_verdrahtet):
        fn()
        print(f"✅ {fn.__name__}")
    for coro in (test_hinweis_ohne_wortlaut, test_versand_wird_wiederholt):
        asyncio.run(coro())
        print(f"✅ {coro.__name__}")
    print("\nAlle Tests zur Log-Durchsicht vom 01.12.–03.12.2026 grün.")


if __name__ == "__main__":
    main()
