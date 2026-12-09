"""
Knöpfe unter dem täglichen Vorschlag an die Dom-Seite (Bauplan 04.12.2026).

Aus einem Vorschlag ohne Knopf wird selten etwas: der Weg über den Coach-Chat
verlangt Freitext und mehrere Rückfragen. Der Wettvorschlag mit seinen zwei
Knöpfen hat gezeigt, dass ein einzelner Tipp diese Hürde nimmt – deshalb hier
derselbe Ein-Tipp-Weg:

  📨 An ihn schicken   – die Herrin-Stimme kündigt dem Sub an, dass heute
                         etwas kommt, und nennt nur, was er vorbereiten soll.
                         Die Szene selbst bleibt eine Überraschung. Daraus wird
                         eine Aufgabe mit Nachfrage am nächsten Tag; die Szene
                         liegt verdeckt am Task (`szene`, `ueberraschung`). Die
                         Dom-Seite bekommt den Wortlaut als Kopie.
  🎲 Anderer Vorschlag – der Vorschlags-Job läuft noch einmal (höchstens
                         MAX_NEU-mal je Vorschlag-Kette); gelernt wird daraus
                         nichts, der alte Vorschlag gilt als „ersetzt".

Die Knöpfe tragen die Kennung des gespeicherten Vorschlags (knowledge_base,
typ tiny_task) – kein Zwischenspeicher, ein Neustart macht sie nicht ungültig.
Sie gelten, solange kein neuerer Vorschlag da ist.
"""
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from bot import state
from bot.messages import t
from bot.prompts import followup as fp
from bot.services import grok, limits_check, persona_config, qdrant, telegram_helper, tts

logger = logging.getLogger(__name__)

MAX_NEU = 3                    # wie bei der Wett-Idee
ANSAGE_MAX_ZEICHEN = 500       # länger ist keine Ankündigung mehr, sondern die Szene
QUELLE = "tiny_task"

# Laufende Schritte je Vorschlag: ein zweiter Tipp währenddessen wird still
# geschluckt (📨 braucht ~10 s für Text + Stimme, 🎲 ein bis zwei Minuten).
_SENDEN_LAEUFT: set[str] = set()
_NEU_LAEUFT: set[str] = set()


def knoepfe(point_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(t("BUTTON_TIPP_SENDEN"), callback_data=f"tipp:senden:{point_id}"),
        InlineKeyboardButton(t("BUTTON_TIPP_NEU"), callback_data=f"tipp:neu:{point_id}"),
    ]])


def szene_oder_aufgabe(task: dict) -> str:
    """Der Text einer Aufgabe für alles NACH seinem „Ja" (Gefühls-Frage,
    Reaktion, Lernen, Bericht an die Dom-Seite): bei einem angekündigten Abend
    die Szene selbst – sie hat stattgefunden und ist kein Geheimnis mehr –,
    sonst der Aufgabentext. Solange offen ist, ob der Abend stattfand, gilt für
    ihn nur der Aufgabentext (die Ankündigung)."""
    return (task.get("szene") if task.get("ueberraschung") else "") or task.get("aufgabe", "")


async def noch_aktuell(point_id: str) -> bool:
    """Gilt der Vorschlag noch? Nur, solange er offen („vorgeschlagen") und der
    jüngste ist – der nächste Vorschlag löst ihn ab."""
    eintrag = await qdrant.get_tiny_task_by_id(point_id) or {}
    if eintrag.get("status") != "vorgeschlagen":
        return False
    neuester = await qdrant.get_latest_tiny_task() or {}
    return neuester.get("qdrant_point_id") == point_id


# ---------------------------------------------------------------------------
# 📨 – Ankündigung an den Sub
# ---------------------------------------------------------------------------

async def _ankuendigung_maengel(text: str, vorschlag: str, sk_hl: list, do_gr: list) -> list[str]:
    """Woran die Ankündigung nachgebessert werden muss. Leer = in Ordnung."""
    from bot.scheduler import schablonen   # lazy: schablonen importiert Services
    klar = tts.entferne_sprech_tags(text or "").strip()
    if len(klar) < 20:
        return ["leer oder zu kurz"]
    maengel = []
    if len(klar) > ANSAGE_MAX_ZEICHEN:
        maengel.append("zu lang – ein bis drei Sätze")
    # Wortfolgen aus dem Vorschlag: dann steht ein Stück der Szene da.
    if schablonen.zitiert_aeusserung(klar, [vorschlag]):
        maengel.append("übernimmt Wortlaut aus dem Vorschlag und verrät damit die Szene")
    try:
        if await limits_check.verletzungen(klar, sk_hl, do_gr):
            maengel.append("berührt eine Grenze")
    except Exception:
        logger.exception("Grenzen-Prüfung der Ankündigung fehlgeschlagen – Entwurf verworfen.")
        maengel.append("ließ sich nicht prüfen")
    return maengel


async def _letzte_ankuendigungen(limit: int = 3) -> list[str]:
    """Die jüngsten Ankündigungen (liegen als `ansage` an ihren Aufgaben) –
    damit die nächste anders klingt. Best-effort."""
    try:
        tasks = await qdrant.get_tasks_by_status(
            ["offen", "gefragt", "gefuehl_pending", "erledigt", "nicht_erledigt"], limit=40, sort_by_datum=True)
        return [str(x["ansage"]) for x in tasks if x.get("ueberraschung") and x.get("ansage")][:limit]
    except Exception:
        logger.exception("Letzte Ankündigungen nicht lesbar – ohne sie weiter.")
        return []


async def ankuendigung_formulieren(vorschlag: str, sk_hl: list, do_gr: list) -> str:
    """Ankündigung in der Herrin-Stimme (ggf. mit Sprech-Tags). Zwei Anläufe;
    trägt auch der zweite einen Mangel oder fällt das Modell aus, gibt es die
    feste Ankündigung ohne jede Einzelheit – 📨 funktioniert damit immer und
    verrät im Zweifel lieber nichts."""
    hinweis = ""
    letzte = await _letzte_ankuendigungen()
    for versuch in (1, 2):
        try:
            text = grok.clean_text(await grok.simple(
                fp.vorschlag_ankuendigung(vorschlag, hinweis, letzte), max_tokens=300, reasoning=True))
        except Exception:
            logger.exception("Ankündigung konnte nicht formuliert werden (Versuch %d).", versuch)
            break
        maengel = await _ankuendigung_maengel(text, vorschlag, sk_hl, do_gr)
        if not maengel:
            return text
        logger.info("Ankündigung mit Mängeln (Versuch %d, %d Mangel/Mängel).", versuch, len(maengel))
        logger.debug("Ankündigungs-Mängel: %s", "; ".join(maengel))
        hinweis = ("Dein letzter Entwurf hatte diese Mängel: " + "; ".join(maengel) + ". Kündige nur an, dass "
                   "etwas kommt, und nenne höchstens, was bereitzulegen ist – in eigenen Worten, nichts aus der Szene.")
    logger.info("Ankündigung: feste Fassung ohne Einzelheiten.")
    anrede = (persona_config.sklave_anrede() or "").strip()
    return t("TIPP_ANKUENDIGUNG_NOTFALL", anrede=f", {anrede}" if anrede else "")


async def _senden(bot, query, point_id: str, eintrag: dict) -> None:
    """Hintergrund-Teil von 📨. Bei einem Fehler bleiben die Knöpfe stehen –
    sie kann gleich noch einmal tippen."""
    try:
        vorschlag = (eintrag.get("inhalt") or "").strip()
        kategorien = list(eintrag.get("kategorien") or [])
        domina_profil = await qdrant.get_user_profile("domina") or {}
        sklave_profil = await qdrant.get_user_profile("sklave") or {}
        ansage = await ankuendigung_formulieren(
            vorschlag, sklave_profil.get("hard_limits", []) or [], domina_profil.get("grenzen", []) or [])
        klartext = tts.entferne_sprech_tags(ansage).strip()
        # Im Fenster der Formulierung kann pausiert oder ein neuer Vorschlag
        # gekommen sein – dann geht nichts mehr an ihn.
        if state.is_paused() or not await noch_aktuell(point_id):
            logger.info("Ankündigung verworfen – Pause oder Vorschlag %s nicht mehr aktuell.", point_id)
            return
        try:
            await telegram_helper.send_sklave(bot, klartext, voice_text=ansage)
        except Exception:
            logger.exception("Ankündigung an den Sub konnte nicht zugestellt werden")
            await query.message.reply_text(t("TIPP_FEHLER"))
            return
        # Ab hier ist sie raus: der Vorschlag gilt als übernommen, auch wenn ein
        # Folgeschritt scheitert (jeder mit eigenem Fangnetz).
        try:
            await qdrant.mark_tiny_task_status(point_id, "uebernommen")
        except Exception:
            logger.exception("Vorschlag %s nicht als übernommen markiert", point_id)
        mit_nachfrage = True
        try:
            await qdrant.erstelle_task(
                t("TIPP_AUFGABE", ansage=klartext),
                kategorien[0] if kategorien else "allgemein",
                domina_profil.get("aktuelles_level", 1),
                quelle=QUELLE, followup_in_tagen=1,
                # Die Szene bleibt bis zum „Ja" in der Nachfrage verdeckt: sichtbar
                # ist für ihn nur der Aufgabentext oben (seine Ankündigung).
                extra={"tiny_task_id": point_id, "szene": vorschlag[:4000], "ueberraschung": True,
                       "ansage": klartext},
            )
        except Exception:
            logger.exception("Aufgabe zur Ankündigung nicht angelegt – ohne Nachfrage.")
            mit_nachfrage = False
        try:
            # Dasselbe Lern-Signal wie der Knopf „Übernommen" der Abend-Rückfrage.
            from bot.handlers import tiny_task_feedback
            await tiny_task_feedback._signal_verbuchen(vorschlag, kategorien, "genutzt")
        except Exception:
            logger.exception("Lern-Signal zum Vorschlag %s nicht verbucht", point_id)
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        from bot.handlers import domina   # lazy: zirkulärer Import
        kopie = telegram_helper.md_einbett_sicher(klartext)
        if mit_nachfrage:
            text = t("TIPP_GESENDET", ansage=kopie, wann=domina._nachfrage_wann(1))
        else:
            text = t("TIPP_GESENDET_OHNE_NACHFRAGE", ansage=kopie)
        await query.message.reply_text(text, parse_mode="Markdown")
        logger.info("Tagesvorschlag %s als Ankündigung an den Sub geschickt (%d Zeichen, Nachfrage: %s).",
                    point_id, len(klartext), "ja" if mit_nachfrage else "nein")
    finally:
        _SENDEN_LAEUFT.discard(point_id)


# ---------------------------------------------------------------------------
# 🎲 – anderer Vorschlag
# ---------------------------------------------------------------------------

async def _neu_wuerfeln(bot, query, point_id: str, zaehler: int) -> None:
    """Hintergrund-Teil von 🎲: der Vorschlags-Job läuft noch einmal und schickt
    den neuen Vorschlag mit eigenen Knöpfen. Bei Misserfolg bleiben die Knöpfe
    des alten stehen."""
    try:
        from bot.scheduler import basis, tiny_task   # lazy: zirkulärer Import
        with basis.in_arbeit(basis.TAGES_VORSCHLAG):   # solange startet kein Coach-Impuls
            neu_id = await tiny_task._tiny_task_vorschlag_senden(
                bot, neuwurf_von={"id": point_id, "neuwurf": zaehler})
        if not neu_id:
            # Abgelöst oder inzwischen verschickt: dann ist nichts zu melden.
            if await noch_aktuell(point_id):
                await query.message.reply_text(t("TIPP_NEU_FEHLER"))
            return
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        logger.info("Tagesvorschlag neu gewürfelt (%s → %s, Wurf %d).", point_id, neu_id, zaehler + 1)
    finally:
        _NEU_LAEUFT.discard(point_id)


# ---------------------------------------------------------------------------
# Knopf-Handler
# ---------------------------------------------------------------------------

async def callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Knöpfe unter dem Tagesvorschlag (Rolle via gates._callback_gate: Dom)."""
    query = update.callback_query
    try:
        _, action, point_id = (query.data or "").split(":", 2)
    except ValueError:
        await query.answer()
        return
    if action not in ("senden", "neu"):
        await query.answer()
        return
    # Doppel-Tipp, während der erste noch läuft: still schlucken.
    if point_id in _SENDEN_LAEUFT or point_id in _NEU_LAEUFT:
        await query.answer()
        return
    eintrag = await qdrant.get_tiny_task_by_id(point_id)
    if not eintrag:
        # Noch nicht gespeichert (Tipp in den ersten Sekunden) oder Ablage kurz
        # nicht erreichbar: Knöpfe stehen lassen, sie tippt einfach noch einmal.
        await query.answer(t("TIPP_FEHLER"))
        return
    if eintrag.get("status") == "uebernommen":
        # Schon verschickt – oder sie hat ihn in der Abend-Rückfrage als
        # übernommen gemeldet: nichts mehr zu tun, die Knöpfe gehen still weg.
        await query.answer()
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        return
    if not (eintrag.get("inhalt") or "").strip() or not await noch_aktuell(point_id):
        await query.answer()
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        await query.message.reply_text(t("TIPP_VERALTET"))
        return
    if state.is_paused():
        await query.answer(t("TIPP_FEHLER"))
        return

    from bot.handlers import waehrung as waehrung_h   # lazy: zirkulärer Import
    if action == "neu":
        zaehler = int(eintrag.get("neuwurf", 0) or 0)
        if zaehler >= MAX_NEU:
            await query.answer()
            await query.message.reply_text(t("TIPP_NEU_LIMIT"))
            return
        # Sofort sichtbare Rückmeldung statt stummer Wartezeit (Reasoning-Modell
        # plus Prüfungen: ein bis zwei Minuten). Im Hintergrund, weil Updates
        # eines Paares seriell laufen – der Chat der anderen Seite stünde sonst.
        await query.answer(t("TIPP_DENKT"))
        _NEU_LAEUFT.add(point_id)
        waehrung_h.im_hintergrund(_neu_wuerfeln(context.bot, query, point_id, zaehler))
        return

    await query.answer(t("TIPP_SCHICKT"))
    _SENDEN_LAEUFT.add(point_id)
    waehrung_h.im_hintergrund(_senden(context.bot, query, point_id, eintrag))
