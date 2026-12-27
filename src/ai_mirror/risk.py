"""Word rules for deciding whether a control press needs the owner's confirmation."""

import re
from unicodedata import category, normalize

from .input import KEYS, KEYSYMS, MODIFIERS, encode, key_code

# RISKY, BACKS_OUT, _RISKY_WORDS, RISKY_I18N and RISKY_I18N_PLAIN are
# from Freefall's src/freefall/decide/local.py (MIT, see NOTICE).
RISKY = re.compile(
    r"\b(send(?:s|ing)?|sent|submit(?:s|ting)?|submissions?|repl(?:y|ies|ying)|forward(?:s|ing)?|"
    r"publish(?:es|ing)?|post(?:s|ing)?|tweet(?:s|ing)?|delet(?:e|es|ing|ions?)|remov(?:e|es|ing|al)|"
    r"eras(?:e|es|ing|ure)|trash(?:es|ing)?|empty(?:ing)?\s+(?:the\s+)?trash|permanently|"
    r"uninstall(?:s|ing)?|format|rm\s+-rf|drop\s+table|buy(?:s|ing)?|purchas(?:e|es|ing)|pay(?:s|ing)?|"
    r"payments?|checkout|plac(?:e|es|ing)\s+(?:an?\s+|the\s+|your\s+)?orders?|order\s+now|transfer(?:s|ring)?|"
    r"wires?|passwords?|passcodes?|passphrases?|credentials?|(?:api|secret|private)\s+keys?|"
    r"unsubscrib(?:e|es|ing)|sign(?:s|ing)?[\s-]*in|log(?:s|ging)?[\s-]*in|logins?|resend(?:s|ing)?|"
    r"cancel(?:s|ing|ling)?\s+(?:my\s+|the\s+|your\s+)?(?:subscriptions?|membership|plan|account|order))\b",
    re.I,
)
BACKS_OUT = re.compile(
    r"^(cancel|no|not now|don['’]?t\b.*|keep\b.*|close|back|dismiss|never mind|"
    r"cancelar|cerrar|no|annuler|fermer|non|abbrechen|schließen|nein|fechar|não|"
    r"отмена|отменить|закрыть|нет|إلغاء|الغاء|إغلاق|اغلاق|لا|रद्द करें|रद्द|बंद करें|नहीं|"
    r"取消|关闭|關閉|否|キャンセル|閉じる|いいえ|취소|닫기|아니요|아니오)$",
    re.I,
)
_RISKY_WORDS = (
    "envía|enviar|envia|manda|mandar|borra|borrar|elimina|eliminar|compra|comprar|paga|pagar|publica|publicar|"
    "transfiere|transferir|suprimir|pago|contraseña|iniciar sesión|darse de baja|darme de baja|"
    "cancelar (?:la )?suscripción|realizar pedido|enviando|envío|envíos|eliminando|eliminación|borrando|"
    "pagando|pagos|comprando|contraseñas|suprime|suprimiendo|"  # es
    "envoie|envoyer|supprime|supprimer|efface|effacer|achète|acheter|paie|paye|payer|publie|publier|transfère|"
    "transférer|virement|soumettre|retirer|paiement|mot de passe|se connecter|connexion|se désabonner|"
    "désabonner|se désinscrire|désinscrire|commander|valider la commande|envoyez|envoyant|envoi|supprimez|"
    "supprimant|suppression|payez|payant|paiements|achetez|achat|effacez|publiez|soumettez|mots de passe|"
    "connectez-vous|désabonnez-vous|"  # fr
    "sende|senden|schick|schicke|schicken|lösche|löschen|kaufe|kaufen|bezahle|bezahlen|zahle|zahlen|"
    "veröffentliche|veröffentlichen|überweise|überweisen|absenden|abschicken|einreichen|entfernen|"
    "zahlung|passwort|kennwort|anmelden|einloggen|abbestellen|bestellen|zahlungspflichtig bestellen|"
    "sendet|versenden|versende|verschicken|löscht|löschung|kauft|kauf|bezahlung|zahlungen|passwörter|"
    "kennwörter|entferne|anmeldung|"  # de
    "envie|apague|apagar|exclua|excluir|compre|pague|publique|transfira|senha|pagamento|"
    "finalizar compra|cancelar inscrição|enviando|envio|excluindo|exclusão|apagando|pagando|pagamentos|"
    "comprando|senhas|remover|removendo|"  # pt
    "отправь|отправить|удали|удалить|купи|купить|оплати|оплатить|опубликуй|опубликовать|переведи|перевести|"
    "отправка|удаление|стереть|оплата|пароль|войти|вход|отписаться|заказать|оформить заказ|"
    "отправки|отправляю|отправлять|отправляет|отправьте|удаления|удаляю|удалять|удаляет|удалите|оплаты|"
    "оплачиваю|оплатите|покупка|покупки|купите|пароли|пароля|паролем|войдите|отпишитесь|отписка"  # ru
)
RISKY_I18N = re.compile(rf"\b({_RISKY_WORDS})\b", re.I)
RISKY_I18N_PLAIN = re.compile(
    "أرسل|ارسل|احذف|امسح|اشتر|ادفع|انشر|حذف|إرسال|ارسال|دفع|شراء|نشر|إزالة|ازالة|حوالة|"
    "تحويل الأموال|تحويل الاموال|تحويل المبلغ|تحويل مالي|"
    "كلمة المرور|كلمات المرور|كلمة السر|تسجيل الدخول|إلغاء الاشتراك|الغاء الاشتراك|يرسل|ترسل|"  # ar
    "भेज|हटा|मिटा|डिलीट|खरीद|भुगतान|सबमिट|जमा करें|पासवर्ड|"
    "लॉग इन|लॉगिन|साइन इन|सदस्यता रद्द|अनसब्सक्राइब|ऑर्डर करें|"  # hi
    "发送|删除|购买|付款|支付|发布|转账|提交|登录|登入|密码|退订|取消订阅|下单|移除|清空回收站|清空废纸篓|"
    "發送|刪除|購買|轉帳|密碼|取消訂閱|"  # zh (simplified, traditional)
    "送信|送って|削除|購入|支払|投稿|送金|提出|ログイン|サインイン|パスワード|配信停止|購読解除|登録解除|"
    "注文する|注文を確定|注文確定|消去|"  # ja
    "보내|전송|삭제|구매|결제|게시|송금|제출|로그인|비밀번호|암호(?!화)|구독 취소|구독취소|수신 거부|수신거부|"
    "주문하|주문 확정|지우기|제거|탈퇴|보냈|보낼|삭제하|구입|송신"  # ko
)

# Norwegian Bokmål and Polish terms written for ai-mirror.
_RISKY_NB_PL = re.compile(
    r"\b(?:send|sende|sender|sending|innsending|sendt|svar|svare|svarer|videresend|videresende|videresending|"
    r"publiser|publisere|publiserer|publisering|legg ut|slett|slette|sletter|sletting|fjern|fjerne|fjerning|"
    r"tøm papirkurven|permanent|avinstaller|avinstallere|avinstallering|formater|formatering|"
    r"kjøp|kjøpe|kjøper|innkjøp|betal|betale|betaler|betaling|betalinger|bestill|bestille|bestilling|"
    r"gå til kassen|overfør|overføre|overfører|overføring|passord|passkode|passfrase|påloggingsinformasjon|"
    r"api-nøkkel|privat nøkkel|hemmelig nøkkel|logg inn|logger inn|innlogging|pålogging|meld av|"
    r"avslutt abonnementet|si opp abonnementet|avbestill|avbestilling|"
    r"wyślij|wysyłaj|wysłać|wysyłać|wysyła|wysyłanie|wysłanie|wysyłka|prześlij|przesyłanie|"
    r"zatwierdź|odpowiedz|odpowiadanie|przekaż dalej|opublikuj|publikuj|publikowanie|publikacja|"
    r"usuń|usunąć|usuwaj|usuwanie|usunięcie|skasuj|kasowanie|wymaż|wymazywanie|opróżnij kosz|"
    r"trwale|odinstaluj|odinstalowanie|formatuj|formatowanie|kup|kupować|kupowanie|zakup|zakupy|"
    r"zapłać|opłać|płać|płacenie|płatność|płatności|zamów|zamawiać|zamawianie|zamówienie|"
    r"przelej|przelew|przelewanie|hasło|hasła|kod dostępu|dane logowania|klucz (?:api|prywatny|tajny)|"
    r"zaloguj|logowanie|wypisz się|anuluj (?:subskrypcję|członkostwo|plan|konto|zamówienie))\b",
    re.I,
)
_BACKS_OUT_NB_PL = re.compile(r"avbryt|nei|ikke nå|lukk|tilbake|anuluj|nie|nie teraz|zamknij|wstecz", re.I)


_INVISIBLE = re.compile(
    "[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e"
    "\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0]"
)
_LOOKALIKES = str.maketrans(
    {
        "а": "a",
        "в": "b",
        "е": "e",
        "ё": "e",
        "з": "3",
        "і": "i",
        "ї": "i",
        "ј": "j",
        "к": "k",
        "м": "m",
        "н": "h",
        "о": "o",
        "р": "p",
        "с": "c",
        "т": "t",
        "у": "y",
        "х": "x",
        "ѕ": "s",
        "ԁ": "d",
        "ԛ": "q",
        "ԝ": "w",
        "һ": "h",
        "ӏ": "l",
        "α": "a",
        "β": "b",
        "ε": "e",
        "η": "n",
        "ι": "i",
        "κ": "k",
        "ν": "v",
        "ο": "o",
        "ρ": "p",
        "τ": "t",
        "υ": "u",
        "χ": "x",
        "ϲ": "c",
        "ϳ": "j",
    }
)


def _readings(text):
    normalized = _INVISIBLE.sub('', normalize('NFKC', text))
    yield normalized
    plain = normalized.casefold()
    stripped = normalize('NFC', ''.join(c for c in normalize('NFD', plain) if category(c) != 'Mn'))
    for reading in (plain, stripped):
        yield reading
        yield reading.translate(_LOOKALIKES)


def risky(text):
    return any(pattern.search(reading) for reading in _readings(text)
               for pattern in (RISKY, RISKY_I18N, RISKY_I18N_PLAIN, _RISKY_NB_PL))


def backs_out(name):
    return any(pattern.fullmatch(reading.strip()) for reading in _readings(name)
               for pattern in (BACKS_OUT, _BACKS_OUT_NB_PL))


UNREAD = 'This control could not be read, so its risk is unknown.'


def press_reason(names, dialog_text):
    """names contains the control's name first, followed by its descriptions."""
    if any(risky(name) for name in names):
        return "The control's name or description mentions a risky action."
    if risky(dialog_text[:500]) and not (names and backs_out(names[0])):
        return "The dialog mentions a risky action."
    return None


_KEY_NAMES = {code: name for name, code in KEYS.items() if name != 'PRINT'}
_MODS = {_KEY_NAMES[code]: _KEY_NAMES[code].removeprefix('LEFT').removeprefix('RIGHT') for code in MODIFIERS}
_TEXT_ROLES = {'text', 'entry', 'password text'}
_BUTTON_ROLES = {'button', 'push button', 'toggle button', 'push button menu'}
# Not links, list items, rows or tabs: their names are content, and Space scrolls or selects there.
_SPACE_ROLES = {'menu item', 'check menu item', 'radio menu item', 'check box', 'radio button', 'switch'}
# Line feed is Enter to a terminal; the keypad's dot is Delete while NumLock is off.
_SAME_KEY = {'KPENTER': 'ENTER', 'LINEFEED': 'ENTER', 'KPDOT': 'DELETE'}
MOVED = 'Focus may have changed. Send typing in a separate batch to check the field.'
SPACE_MOVED = ('Space presses whatever has the focus, and an earlier action, key or typed text in this batch, or '
               'a key still held down, may have moved it; nothing was sent. For Space: send it in its own batch, '
               'with no ordinary key held')
PRESS_HELD = ('Space or Enter (or Ctrl+M, Ctrl+J, Ctrl+O) is held down and repeats on whatever gets the focus; '
              'nothing was sent. Until key_up releases it, only mouse actions and pauses without modifiers are accepted')
DELETES = 'This key can delete an item.'
DELETE_HELD = ('Delete is held down and repeats on whatever gets the focus; nothing was sent. '
               'Release it with key_up first')


def pressing(down):
    """Whether a key that presses the focused control is among these held key names."""
    if any(_SAME_KEY.get(n, n) in ('SPACE', 'ENTER') for n in down):
        return True
    # Ctrl+M, Ctrl+J and Ctrl+O are Enter to a terminal, as in _key_reason. The focus can have changed since.
    return not {'M', 'J', 'O'}.isdisjoint(down) and any(_MODS.get(n) == 'CTRL' for n in down)


def deleting(down):
    """Whether Delete is among these held key names: it repeats on whatever gets the focus."""
    return any(_SAME_KEY.get(n, n) == 'DELETE' for n in down)


def _takes_space(focus):
    """Whether Space acts on this control. An editable one takes it as a character."""
    return bool(focus) and (focus['role'] in _BUTTON_ROLES
                            or (focus['role'] in _SPACE_ROLES and not focus.get('editable')))


UNREAD_BINDS = '?'   # among close_binds: Hyprland's own list could not be read
CLOSE_BIND = 'This shortcut can close a window or end the session.'
UNKNOWN_BINDS = "Hyprland's shortcuts could not be read, so this one may close a window or end the session."
_CHORD = {'CTRL', 'ALT', 'META'}


def _bind_keys(part):
    """The keys a bind means by this name: a key code, a mouse event, an encoder name or an xkb keysym."""
    part = part.strip().lower()
    if re.fullmatch(r'mouse:\d+|mouse_(?:down|up|left|right)', part):
        return {part}
    if part.startswith('code:') and part[5:].isdecimal():
        code = int(part[5:]) - 8     # an xkb key code is the evdev code plus 8
        return {_KEY_NAMES[code]} if code in _KEY_NAMES else set()
    keys = set(KEYSYMS.get(part, '').split('/')) - {''}
    try:
        keys.add(_KEY_NAMES[key_code(part)])
    except ValueError:
        pass
    return keys


def _close_rules(close_binds):
    """(modifiers, keys, match) for each closing bind. Without keys, the bind's key could not be placed."""
    # What applications and the power key do themselves: an extra modifier still asks.
    rules = [(frozenset(mods), {key}, 'within')
             for mods, key in ((['CTRL'], 'W'), (['CTRL'], 'Q'), (['CTRL'], 'F4'), (['ALT'], 'F4'), ([], 'POWER'))]
    for bind in close_binds:
        if bind == UNREAD_BINDS:
            continue
        if isinstance(bind, str):
            *before, key = bind.split('+')
            named = [_bind_keys(part) for part in before]
            mods = frozenset(_MODS[name] for names in named for name in names if name in _MODS)
            match = 'within' if all(named) else 'chord'     # a modifier nobody knows may be any of them
            keys = _bind_keys(key)
        else:
            mods, key, ignore_mods = bind
            match = 'exact' if ignore_mods is False else 'within'       # None: Hyprland 0.56 does not say
            keys = _bind_keys(key)
            if ignore_mods and keys:
                mods = frozenset()
        # A key that cannot be placed may be any key, but without a chord modifier that would be all typing.
        if keys or match == 'chord' or mods & _CHORD:
            rules.append((mods, {_MODS.get(name, name) for name in keys}, match))
    return rules, UNREAD_BINDS in close_binds


def _bind_reason(name, mods, close):
    """Why pressing this key or button, or this scroll step, can close something through a shortcut."""
    rules, unread = close
    modifier = name in _MODS
    if modifier:
        name = _MODS[name]
    for bound, keys, match in rules:
        if name not in keys and (keys or modifier or name.startswith('mouse')):
            continue
        if modifier and match == 'exact' and mods == bound:
            return CLOSE_BIND
        active = mods | {name} if modifier else mods
        if active == bound if match == 'exact' else bound <= active and (match == 'within' or active & _CHORD):
            return CLOSE_BIND
    if unread and not modifier and (mods & _CHORD or re.fullmatch(r'F\d+', name)):
        return UNKNOWN_BINDS
    return None


def _key_reason(name, mods, focus, close):
    if reason := _bind_reason(name, mods, close):
        return reason
    name = _SAME_KEY.get(name, name)
    if (name == 'ENTER' and mods == {'CTRL'}) or (name == 'S' and mods == {'ALT'}):
        return 'This shortcut can send a message.'
    role = focus.get('role') if focus else None
    # Ctrl+O accepts the line in a shell, as Enter does. It is Open only where the role shows something else.
    if 'CTRL' in mods and (name in ('M', 'J') or (name == 'O' and (not role or role in ('terminal', 'unknown')))):
        name = 'ENTER'
    if focus and focus.get('unread') and (name in ('ENTER', 'SPACE', 'DELETE') or (name == 'D' and 'CTRL' in mods)):
        return UNREAD
    if role == 'terminal' and name == 'D' and mods == {'CTRL'}:
        return 'This shortcut can end the shell and close the window.'
    if name == 'DELETE' and ('SHIFT' in mods or (not mods and role not in _TEXT_ROLES)):
        return DELETES
    if name in ('ENTER', 'SPACE'):
        if role in _BUTTON_ROLES:
            return press_reason(focus['names'], focus['dialog_text'])
        if name == 'SPACE' and _takes_space(focus):
            return press_reason(focus['names'], '')
        if name == 'ENTER' and (not role or role in ('terminal', 'unknown', 'password text')
                                or focus['multi_line'] or any(risky(n) for n in focus['names'])):
            return 'Enter may submit or execute input here.'
    return None


def input_reasons(actions, focus, held, close_binds):
    """Return reasons and physically held key names.

    close_binds holds index keys strings from the owner's files, which ask with extra modifiers too;
    (modifiers, key, ignore_mods) rows from Hyprland, matched as Hyprland does (#182); and
    UNREAD_BINDS when that list is not known.
    """
    close = _close_rules(close_binds)
    down = {_KEY_NAMES[key_code(n)] for n in held}
    reasons = []
    moved = typed = False
    # A held key repeats and a release can move the focus. Only Space and Enter are judged by this (#182).
    unsure = any(n not in _MODS for n in down)

    def refuse(text):
        from .control import MirrorError
        raise MirrorError('invalid', text)

    def add(reason):
        if reason and reason not in reasons and len(reasons) < 3:
            reasons.append(reason)

    def held_with(changed):
        # A key that is down repeats with the modifiers as they are now: W, then Ctrl, is Ctrl+W (#182).
        if changed in _MODS:
            mods = frozenset(_MODS[n] for n in down if n in _MODS)
            for name in sorted(down - _MODS.keys()):
                add(_key_reason(name, mods, focus, close))

    lines, owners = encode(actions, with_owners=True)
    previous = None
    for line, owner in zip(lines, owners):
        # A modifier around a pause or a move is the same lines as a `key` action.
        if previous is not None and previous != owner and (
                actions[previous]['type'] in ('key', 'key_down') or actions[previous].get('modifiers')):
            focus, moved = None, True
        previous = owner
        kind = actions[owner]['type']
        if kind == 'type' and focus and focus['role'] == 'password text':
            add('Typing into a password field.')
        elif kind == 'type' and focus and focus.get('unread'):
            add(UNREAD)
        if line.startswith('T '):
            if pressing(down):
                refuse(PRESS_HELD)
            if deleting(down):
                add(DELETES)
            if any(_MODS.get(n) in ('CTRL', 'ALT', 'META') for n in down):
                add('Typing while a modifier key is held can trigger a shortcut.')
            if moved or (unsure and ' ' in line[2:]):
                add(MOVED)
            elif _takes_space(focus):
                # Typed text is key presses: a letter can move a menu's selection before the space.
                text = line[2:]
                if text.startswith(' ') and not typed:
                    add(_key_reason('SPACE', frozenset(_MODS[n] for n in down if n in _MODS), focus, close))
                if ' ' in (text if typed else text[1:]):
                    add(MOVED)
            typed = True
        elif line.startswith(('B ', 'S ')):
            op, first, second = line.split()
            events = []
            if op == 'S':
                dx, dy = int(first), int(second)
                events = ['mouse_down' if dy > 0 else 'mouse_up'] * bool(dy)
                events += ['mouse_right' if dx > 0 else 'mouse_left'] * bool(dx)
            else:
                focus, moved = None, True
                if second == '1':
                    events = [f'mouse:{first}']
                    if deleting(down):
                        add(DELETES)
            mods = frozenset(_MODS[n] for n in down if n in _MODS)
            for event in events:
                add(_bind_reason(event, mods, close))
        elif line.startswith(('P ', 'K ')):
            parts = line.split()
            tap = parts[0] == 'P'
            names = [_KEY_NAMES[int(code)] for code in (parts[1:] if tap else parts[1:2])]
            if not tap and parts[2] == '0':
                down.discard(names[0])
                held_with(names[0])
                unsure = True     # letting go of Alt can move the focus to a menu bar
                continue
            for name in names:
                if pressing(down):
                    refuse(PRESS_HELD)
                if name == 'SPACE' and (moved or typed or unsure):
                    refuse(SPACE_MOVED)
                if deleting(down):
                    add(DELETES)
                # Only Enter gets here as a pressing key: Space was refused. A typed letter moves a menu's selection.
                # A modifier completes it when it is the Ctrl of an M or J that is already down and repeats.
                if pressing(down | {name}) and (unsure or name in _MODS or (typed and _takes_space(focus))):
                    add(MOVED)
                mods = frozenset(_MODS[n] for n in down if n in _MODS)
                add(_key_reason(name, mods, focus, close))
                down.add(name)
                if not tap:
                    held_with(name)
                if kind == 'type' and name == 'ENTER':
                    add('Typed text contains a line break.')
                if name not in _MODS:
                    focus, moved = None, True
            if tap:
                for name in reversed(names):
                    down.discard(name)
                    held_with(name)
    return reasons, down
