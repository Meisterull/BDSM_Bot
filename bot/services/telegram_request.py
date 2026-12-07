"""
Telegram-Anfragen mit Neuversuch, wenn die Verbindung gar nicht zustande kam.

Log 03.12.2026: Eine geplante Nachricht (Trainingsübung) ging verloren, weil
beim Versand kurz keine Verbindung zu Telegram aufgebaut werden konnte
(httpx.ConnectError). PTB wiederholt nur den Nachrichten-ABRUF von selbst –
ein Versand bricht beim ersten Fehler ab, der Job gibt auf.

Wiederholt wird ausschließlich, was nachweislich NIE bei Telegram ankam: Die
Verbindung wurde abgelehnt/nicht gefunden (ConnectError) oder ihr Aufbau lief
in die Zeitgrenze (ConnectTimeout). In beiden Fällen ist noch kein Byte der
Anfrage unterwegs gewesen, eine Wiederholung kann also nichts doppelt
zustellen. Alles andere (Lese-/Schreib-Timeout, Abbruch mitten in der Antwort,
HTTP-Fehler) bleibt beim ersten Versuch – dort kann die Nachricht trotz Fehler
angekommen sein.

Sitzt unterhalb aller Bot-Methoden (send_message, send_voice, edit…, auch
reply_text der Handler); der Nachrichten-Abruf (getUpdates) hat in PTB ein
eigenes Request-Objekt mit eigener Wiederholung und bleibt unberührt.
"""
import asyncio
import logging

import httpx

logger = logging.getLogger(__name__)

# Wartezeiten vor dem 2. und 3. Versuch. Die Aussetzer im Log dauerten meist
# unter 2 s, der längste rund 20 s – zwei Neuversuche decken den Normalfall,
# ohne einen Job oder eine Antwort lange aufzuhalten.
PAUSEN = (2.0, 6.0)


def nie_gesendet(fehler: BaseException) -> bool:
    """Kam die Anfrage nachweislich nie bei Telegram an? PTB verpackt den
    httpx-Fehler (NetworkError/TimedOut) und hängt das Original als Ursache an."""
    ursache = fehler.__cause__
    return ursache is not None and isinstance(ursache, (httpx.ConnectError, httpx.ConnectTimeout))


async def mit_verbindungs_retry(aufruf, pausen: tuple = PAUSEN, schlaf=asyncio.sleep):
    """Führt `aufruf()` aus; kam die Verbindung nicht zustande, nach einer kurzen
    Pause noch einmal (je Eintrag in `pausen` ein Neuversuch). Jeder andere
    Fehler – und der letzte Verbindungsfehler – geht unverändert nach oben."""
    for nummer, pause in enumerate((*pausen, None), start=1):
        try:
            ergebnis = await aufruf()
        except Exception as e:
            if pause is None or not nie_gesendet(e):
                raise
            logger.warning(
                "Telegram nicht erreichbar (Verbindung kam nicht zustande: %s) – neuer Versuch in %.0f s (%d/%d).",
                type(e.__cause__).__name__, pause, nummer, len(pausen))
            await schlaf(pause)
            continue
        if nummer > 1:
            logger.info("Telegram wieder erreichbar – Anfrage im %d. Versuch zugestellt.", nummer)
        return ergebnis


def request_mit_retry(**kwargs):
    """Request-Objekt für `ApplicationBuilder.request()`. PTB-Import erst hier:
    das Modul bleibt ohne installiertes PTB importierbar (lokale Tests)."""
    from telegram.request import HTTPXRequest

    class VerbindungsRetryRequest(HTTPXRequest):
        async def do_request(self, *args, **kw):
            basis = super().do_request
            return await mit_verbindungs_retry(lambda: basis(*args, **kw))

    return VerbindungsRetryRequest(**kwargs)
