"""
Ziel-Tracking Handler – /ziele zeigt Fortschritt zu den gesetzten Zielen.
Nur für Domina.
"""
import logging
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.ext import ContextTypes

from bot import config, state
from bot.services import paare
from bot.services import qdrant, grok, telegram_helper, kontext_pflege, zeiten
from bot.messages import t

logger = logging.getLogger(__name__)


async def show(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/ziele – zeigt Ziele aus dem Onboarding + aktuellen Fortschritt."""
    chat_id = str(update.effective_chat.id)
    if chat_id != paare.dom_chat_id():
        return

    domina_profile = await qdrant.get_user_profile("domina") or {}
    ziele = domina_profile.get("ziele", "")
    level = domina_profile.get("aktuelles_level", 1)
    erfahrungsstand = domina_profile.get("erfahrungsstand", "Anfänger")
    interessen = domina_profile.get("interessen", [])

    # Erst auf leere Ziele prüfen – sonst widersprechen sich Warte- und Leer-Text.
    if not ziele:
        await update.message.reply_text(t("ZIELE_KEINE"))
        return

    await update.message.reply_text(t("ZIELE_WARTE"))
    erledigte = await qdrant.get_completed_task_count("sklave")

    # Letzte erledigte Aufgaben für Kontext laden – serverseitig sortiert
    # (Review D8/M4: sonst ab >100 Tasks willkürliche Teilmenge)
    letzte_tasks_sorted = await qdrant.get_tasks_by_status(["erledigt"], limit=5, sort_by_datum=True)
    aufgaben_str = "\n".join(
        "- " + zeiten.mit_alter_label(t.get('aufgabe', ''), t.get('erteilt_am', ''))
        + (f" (Gefühl: {t.get('gefuehl')})" if kontext_pflege.gefuehl_brauchbar(t.get('gefuehl')) else "")
        for t in letzte_tasks_sorted
    ) or "Noch keine Aufgaben erledigt."

    from bot.prompts import coach_persona
    system = f"""Du schaust mit der Domina auf ihre Ziele – wie eine vertraute Freundin, die ehrlich einschätzt, wo sie steht.

{coach_persona.fuer_strukturierten_output()}

Sag ihr im Fließtext (kein Formular, keine Überschriften): wo sie bezogen auf ihre Ziele gerade steht, was konkret gut läuft, und EINEN nächsten Fokus, der sie ihren Zielen näher bringt.
Kompakt (max. 10 Sätze), ehrlich statt Schaum. Kein [AUFGABE: ...] Tag."""
    prompt = f"""Ziele der Domina (aus dem Onboarding):
{ziele}

Aktueller Stand:
  Level: {level} von 5 (1=Einsteigerin, 5=sehr erfahren)
  Erfahrungsstand: {erfahrungsstand}
  Interessen: {', '.join(interessen) if interessen else 'nicht angegeben'}
  Erledigte Aufgaben gesamt: {erledigte}

Letzte erledigte Aufgaben:
{aufgaben_str}"""

    try:
        analyse = await grok.simple(prompt, system=system, reasoning=True)
        await telegram_helper.reply_markdown_safe(
            update.message,
            t("ZIELE_PREFIX", ziele=ziele, analyse=analyse),
        )
    except Exception:
        logger.exception("Fehler bei /ziele")
        await update.message.reply_text(t("FEHLER_LADEN"))


# --- Wöchentliche Ziel-Erinnerung ---------------------------------------------
# Log 07.12.2026: Die Erinnerung wiederholte sich Woche für Woche fast wörtlich.
# Das Modell kannte nur die Ziele, die Stufe als nackte Zahl und die Gesamtzahl
# erledigter Aufgaben seit dem Start – beides steht oft wochenlang still, und
# „Stufe x/5“ las sich wie ein Wochenstand. Darum kennt sie jetzt ihre letzten
# Texte (Profil-Feld `ziel_erinnerung_letzte`) und bekommt Zahlen nur, wenn sich
# seit der letzten Erinnerung etwas bewegt hat. Stillstand wird nie genannt –
# wie oft die beiden den Bot nutzen, ist kein Maßstab.
_ZIEL_MERKE = 4                 # so viele frühere Erinnerungen kennt der Prompt
_ZIEL_FOLGE = 5                 # Wörter am Stück, die als übernommene Wendung zählen


def _als_zahl(wert, ersatz: int = 0) -> int:
    try:
        return int(wert)
    except (TypeError, ValueError):
        return ersatz


def _wortfolgen(text: str, n: int = _ZIEL_FOLGE) -> list[str]:
    w = re.sub(r"[^\w ]", " ", (text or "").lower()).split()
    return list(dict.fromkeys(" ".join(w[i:i + n]) for i in range(len(w) - n + 1)))


def _uebernommen(text: str, frueher: list[str]) -> list[str]:
    """Wendungen (fünf Wörter am Stück), die schon in einer früheren Erinnerung standen."""
    alt = {f for v in frueher for f in _wortfolgen(v)}
    return [f for f in _wortfolgen(text) if f in alt]


def _zahlen_zeilen(level: int, erledigte: int, letzte: dict) -> str:
    """Zahlen für den Prompt. Beim ersten Mal die Gesamtwerte, klar benannt;
    danach nur, was seit der letzten Erinnerung dazugekommen ist – sonst nichts."""
    if "erledigt" not in letzte:
        return (f"Ihre Erfahrungsstufe als Domina: {level} von 5 (1 = Einsteigerin, 5 = sehr erfahren)\n"
                f"Erledigte Aufgaben seit Beginn insgesamt: {erledigte} (Gesamtzahl, kein Wochenstand)")
    zeilen = []
    neu = erledigte - _als_zahl(letzte.get("erledigt"))
    if neu > 0:
        zeilen.append(f"Seit der letzten Erinnerung neu erledigte Aufgaben: {neu}")
    vorher = _als_zahl(letzte.get("level"))
    if vorher and level > vorher:
        zeilen.append(f"Ihre Erfahrungsstufe als Domina ist seitdem gestiegen: von {vorher} auf {level} (von 5)")
    return "\n".join(zeilen)


def _ziel_system(frueher: list[str], jetzt: datetime | None = None) -> str:
    from bot.prompts import coach_persona
    # Mit Uhrzeit: Nur mit dem Wochentag schrieb das Modell um 20 Uhr „Montagmorgen“ (Probe 07.12.2026).
    from bot.prompts.followup.aufgaben_vorschlag import _heute_zeile
    jetzt = jetzt or datetime.now(ZoneInfo(config.TIMEZONE))
    system = (
        "Schreibe der Domina eine kurze wöchentliche Ziel-Erinnerung – wie eine Freundin, die beiläufig "
        "nachhakt.\n\n"
        f"{coach_persona.fuer_coach_prompt()}\n\n"
        f"{_heute_zeile(jetzt)} Die Erinnerung kommt einmal pro Woche zum Wochenanfang: "
        "Schau nach vorn auf die neue Woche – frag nicht, wie die Woche bisher gelaufen ist.\n"
        "Drei bis vier Sätze: Stell EIN Ziel aus ihrer Liste in den Mittelpunkt und gib ihr dazu einen kleinen, "
        "konkreten Anstoß für diese Woche – etwas, das sie im Alltag mit ihm ausprobieren kann, in klaren, "
        "einfachen Worten. Kein [AUFGABE: ...] Tag.\n"
        "Zahlen nennst du nur, wenn unten welche stehen – und dann genau mit der Bedeutung, die dort steht.")
    if frueher:
        system += ("\n\nSo hast du sie in den letzten Wochen erinnert – heute DEUTLICH anders: anderer Einstieg, "
                   "möglichst ein anderes Ziel im Mittelpunkt, ein anderer Anstoß. Übernimm keine Sätze und keine "
                   "Wendungen daraus:\n" + "\n".join(f"- {' '.join(f.split())[:300]}" for f in frueher))
    return system


async def send_ziel_erinnerung(bot) -> None:
    """
    Wird vom Scheduler aufgerufen (z.B. wöchentlich montags).
    Schickt der Domina eine kurze Ziel-Erinnerung.
    """
    from bot.prompts import followup as fp
    domina_profile = await qdrant.get_user_profile("domina") or {}
    ziele = domina_profile.get("ziele", "")
    level = _als_zahl(domina_profile.get("aktuelles_level", 1), 1)
    erledigte = await qdrant.get_completed_task_count("sklave")

    if not ziele:
        return

    letzte = domina_profile.get("ziel_erinnerung_letzte") or {}
    if not isinstance(letzte, dict):
        letzte = {}
    frueher = [str(x) for x in (letzte.get("texte") or []) if x][:_ZIEL_MERKE]
    system = _ziel_system(frueher)
    prompt = fp.nutzer_text("Ihre Ziele", ziele)
    zahlen = _zahlen_zeilen(level, erledigte, letzte)
    if zahlen:
        prompt += "\n\n" + zahlen

    try:
        erinnerung = await grok.simple(prompt, system=system)
        doppelt = _uebernommen(erinnerung, frueher)
        if doppelt:
            logger.info("Ziel-Erinnerung übernimmt %d Wendung(en) von früher – einmal neu.", len(doppelt))
            try:
                zweiter = await grok.simple(prompt, system=(
                    system + "\n\nDein letzter Entwurf übernahm Wendungen aus früheren Erinnerungen ("
                    + "; ".join(f"„{d}“" for d in doppelt[:3]) + "). Schreib sie neu, ohne das."))
                if zweiter and len(_uebernommen(zweiter, frueher)) < len(doppelt):
                    erinnerung = zweiter
            except Exception:
                logger.warning("Ziel-Erinnerung: zweiter Versuch fehlgeschlagen – der erste gilt.", exc_info=True)
        # Re-Check NACH dem LLM-Await (TOCTOU): Safeword/Flow im Generierungs-Fenster
        if state.is_paused() or state.get_mode(paare.dom_chat_id()) not in ("chat", None):
            logger.info("Ziel-Erinnerung nach Generierung verworfen – Pause/Mode geändert.")
            return
        await telegram_helper.send_domina(
            bot, t("ZIELE_ERINNERUNG_PREFIX", erinnerung=erinnerung)
        )
    except Exception as e:
        logger.error("Fehler bei Ziel-Erinnerung: %s", e)
        return
    try:
        await qdrant.patch_profile_fields("domina", {"ziel_erinnerung_letzte": {
            "texte": ([erinnerung] + frueher)[:_ZIEL_MERKE], "level": level, "erledigt": erledigte}})
    except Exception:
        logger.warning("Ziel-Erinnerung: Stand nicht gespeichert – nächste Woche ohne Vergleich.", exc_info=True)