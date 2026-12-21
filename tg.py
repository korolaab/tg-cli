#!/usr/bin/env python3
"""tg — Telegram CLI для агентов (Claude Code / opencode) и для себя.

Читает чаты и пишет в них от личного аккаунта. Всё, что отправлено через
`send`, начинается с пометки MARK — по ней видно, что писал агент.
Отправка возможна только в «Избранное» (me) и в чаты из ~/.tg/allowed/<account>.

Аккаунты: ~/.tg/sessions/<name>.session, выбор --account NAME или TG_ACCOUNT,
иначе имя из ~/.tg/default, иначе main. Новый аккаунт: tg login --account NAME (QR).
"""
import argparse, asyncio, fcntl, getpass, os, sys, time
from pathlib import Path

from telethon import TelegramClient, utils
from telethon.errors import SessionPasswordNeededError

HOME = Path(os.environ.get("TG_HOME", Path.home() / ".tg"))
SESSIONS = HOME / "sessions"
ALLOWED = HOME / "allowed"
API_ID = 2040                                   # публичные ключи из примеров Telethon; свои — TG_API_ID/TG_API_HASH
API_HASH = "b18441a1ff607e10a989891a5462e627"
API_ID = int(os.environ.get("TG_API_ID", API_ID))
API_HASH = os.environ.get("TG_API_HASH", API_HASH)


def parse_proxy(url):
    """TG_PROXY: socks5://host:port; пустая строка — без прокси."""
    if not url:
        return None
    scheme, _, rest = url.partition("://")
    host, _, port = rest.rpartition(":")
    return (scheme, host, int(port))


PROXY = parse_proxy(os.environ.get("TG_PROXY", "socks5://127.0.0.1:1080"))
MARK = os.environ.get("TG_MARK", "🤖 [agent]")
MAX_LEN = 4096


def default_account():
    if os.environ.get("TG_ACCOUNT"):
        return os.environ["TG_ACCOUNT"]
    try:
        return (HOME / "default").read_text().strip() or "main"
    except OSError:
        return "main"


def die(msg, code=1):
    print(f"tg: {msg}", file=sys.stderr)
    sys.exit(code)


def session_path(account):
    if not account.replace("-", "").replace("_", "").isalnum():
        die(f"плохое имя аккаунта: {account!r}")
    return SESSIONS / account


class SessionLock:
    """Сессия — sqlite: два процесса одновременно дают `database is locked`.
    Ждём чужой вызов до 60 с вместо падения."""
    def __init__(self, account):
        self.path = SESSIONS / f"{account}.lock"

    def __enter__(self):
        self.f = open(self.path, "w")
        deadline = time.time() + 60
        while True:
            try:
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except BlockingIOError:
                if time.time() > deadline:
                    die("сессия занята другим вызовом tg больше 60 с")
                time.sleep(0.3)

    def __exit__(self, *a):
        self.f.close()


def make_client(account):
    return TelegramClient(str(session_path(account)), API_ID, API_HASH, proxy=PROXY)


async def connect(account):
    if not (SESSIONS / f"{account}.session").exists():
        die(f"нет аккаунта {account!r}. Есть: {', '.join(list_accounts()) or '—'}. "
            f"Добавить: tg login --account {account}")
    c = make_client(account)
    await c.connect()
    if not await c.is_user_authorized():
        await c.disconnect()
        die(f"сессия {account!r} не авторизована: tg login --account {account}")
    return c


def list_accounts():
    return sorted(p.stem for p in SESSIONS.glob("*.session"))


def sender_label(m, me_id):
    text = m.raw_text or ""
    if text.startswith(MARK):
        return "agent"
    if m.out or m.sender_id == me_id:
        return "me"
    s = m.sender
    if s is None:
        return str(m.sender_id or "?")
    name = utils.get_display_name(s)
    return name or (f"@{s.username}" if getattr(s, "username", None) else str(s.id))


def media_label(m):
    if not m.media:
        return ""
    if m.file and m.file.name:
        return f" [файл: {m.file.name}]"
    if m.photo:
        return " [фото]"
    return f" [{type(m.media).__name__}]"


async def resolve(c, chat):
    if chat in ("me", "self", "saved"):
        return await c.get_me(input_peer=False)
    try:
        return await c.get_entity(int(chat) if chat.lstrip("-").isdigit() else chat)
    except ValueError:
        pass
    # по названию среди диалогов
    async for d in c.iter_dialogs():
        if d.name == chat:
            return d.entity
    die(f"чат не найден: {chat}")


# ---------- команды ----------

async def cmd_accounts(args):
    accs = list_accounts()
    if not accs:
        print("аккаунтов нет. Добавить: tg login --account main")
        return
    for a in accs:
        with SessionLock(a):
            c = make_client(a)
            try:
                await c.connect()
                if await c.is_user_authorized():
                    me = await c.get_me()
                    who = f"{utils.get_display_name(me)} @{me.username or '-'}"
                else:
                    who = "НЕ авторизован"
            except Exception as e:
                who = f"ошибка: {e}"
            finally:
                await c.disconnect()
        allowed = ALLOWED / a
        n = len(read_allowed(a)) if allowed.exists() else 0
        print(f"{a:<12} {who}   (разрешено для send: me + {n})")


async def cmd_login(args):
    import qrcode
    path = SESSIONS / f"{args.account}.session"
    with SessionLock(args.account):
        c = make_client(args.account)
        await c.connect()
        try:
            if await c.is_user_authorized():
                me = await c.get_me()
                print(f"уже авторизован: {utils.get_display_name(me)} @{me.username or '-'}")
                return
            qr = await c.qr_login()
            while True:
                q = qrcode.QRCode(border=1)
                q.add_data(qr.url)
                q.print_ascii(invert=True)
                print("Telegram → Настройки → Устройства → Подключить устройство")
                try:
                    await qr.wait(timeout=60)
                    break
                except asyncio.TimeoutError:
                    await qr.recreate()
                except SessionPasswordNeededError:
                    await c.sign_in(password=getpass.getpass("Пароль 2FA: "))
                    break
            me = await c.get_me()
            print(f"готово: {args.account} = {utils.get_display_name(me)} @{me.username or '-'}")
        finally:
            await c.disconnect()
            if path.exists():
                path.chmod(0o600)


async def cmd_dialogs(c, args):
    async for d in c.iter_dialogs(limit=args.limit):
        print(f"{d.id:>14} | {(d.name or '')[:40]:<40} | непрочитано {d.unread_count}")


async def cmd_read(c, args):
    ent = await resolve(c, args.chat)
    me_id = (await c.get_me(input_peer=True)).user_id
    msgs = await c.get_messages(ent, limit=args.limit)
    for m in reversed(msgs):                     # старые сверху, как в чате
        if args.no_agent and (m.raw_text or "").startswith(MARK):
            continue
        text = (m.raw_text or "")
        if not args.full:
            text = text.replace("\n", " ")[:500]
        print(f"#{m.id} [{m.date.astimezone():%m-%d %H:%M}] {sender_label(m, me_id)}:"
              f"{media_label(m)} {text}")


def read_allowed(account):
    f = ALLOWED / account
    if not f.exists():
        return []
    return [l.split("#")[0].strip() for l in f.read_text().splitlines()
            if l.split("#")[0].strip()]


async def check_allowed(c, account, ent):
    me = await c.get_me()
    target = utils.get_peer_id(ent)
    if target == me.id:
        return
    for entry in read_allowed(account):
        try:
            e = await resolve(c, entry)
        except SystemExit:
            continue
        if utils.get_peer_id(e) == target:
            return
    die(f"чат {utils.get_display_name(ent) or target} ({target}) не в {ALLOWED / account}. "
        f"Отправка запрещена.", 2)


def chunks(text):
    room = MAX_LEN - len(MARK) - 1
    while text:
        yield text[:room]
        text = text[room:]


async def cmd_send(c, args):
    if args.text == "-":
        text = sys.stdin.read()
    else:
        text = args.text or ""
    text = text.strip()
    if not text and not args.attach:
        die("пустое сообщение")
    ent = await resolve(c, args.chat)
    await check_allowed(c, args.account, ent)
    sent = []
    if args.attach:
        caption = f"{MARK} {text}".strip()[:1024]
        m = await c.send_file(ent, args.attach, caption=caption)
        sent.append(m.id)
    else:
        for part in chunks(text):
            m = await c.send_message(ent, f"{MARK} {part}", link_preview=False)
            sent.append(m.id)
    where = "Избранное" if utils.get_peer_id(ent) == (await c.get_me()).id \
        else utils.get_display_name(ent)
    print(f"отправлено в {where}: "
          + ", ".join(f"#{i}" for i in sent))


async def cmd_download(c, args):
    ent = await resolve(c, args.chat)
    m = await c.get_messages(ent, ids=args.msg_id)
    if not m or not m.media:
        die(f"в сообщении #{args.msg_id} нет файла")
    path = await m.download_media(file=args.dir)
    print(path)


async def cmd_search(c, args):
    found = 0
    async for d in c.iter_dialogs():
        try:
            async for m in c.iter_messages(d.entity, search=args.query, limit=args.limit):
                print(f"[{m.date:%m-%d %H:%M}] {(d.name or '')[:30]:<30} | "
                      + (m.raw_text or "").replace("\n", " ")[:500])
                found += 1
        except Exception:
            pass
        if found >= args.limit:
            break


async def cmd_channel(c, args):
    ent = await c.get_entity(args.channel)
    print(f"### {utils.get_display_name(ent)}")
    async for m in c.iter_messages(ent, limit=args.limit):
        print(f"{m.id:>6} | [{m.date:%m-%d %H:%M}] " + (m.raw_text or "").replace("\n", " ")[:500])


async def cmd_comments(c, args):
    from telethon.tl.functions.messages import GetDiscussionMessageRequest
    ent = await c.get_entity(args.channel)
    post = (await c.get_messages(ent, ids=[args.post]))[0] if args.post > 0 else None
    post = post or (await c.get_messages(ent, limit=1))[0]
    print(f"### Комментарии: {utils.get_display_name(ent)} пост {post.id}")
    try:
        disc = await c(GetDiscussionMessageRequest(peer=ent, msg_id=post.id))
        replies = await c.get_messages(disc.messages[0].peer_id,
                                       reply_to=disc.messages[0].id, limit=args.limit)
    except Exception as e1:
        try:
            replies = await c.get_messages(ent, reply_to=post.id, limit=args.limit)
        except Exception as e2:
            print("(комментариев нет / выключены)", e1, "/", e2)
            return
    for m in replies:
        print(f"{m.id:>6} | [{m.date:%m-%d %H:%M}] " + (m.raw_text or "").replace("\n", " ")[:500])


async def cmd_info(c, args):
    from telethon.tl.functions.channels import GetFullChannelRequest
    ent = await c.get_entity(args.channel)
    full = await c(GetFullChannelRequest(ent))
    print("title:", utils.get_display_name(ent))
    print("username:", "@" + (ent.username or "-"))
    print("about:", (full.full_chat.about or "").replace("\n", " ")[:200])
    print("subscribers:", getattr(full.full_chat, "participants_count", None))


def build_parser():
    p = argparse.ArgumentParser(prog="tg", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--account", "-a", default=default_account(),
                   help="аккаунт (по умолчанию $TG_ACCOUNT, затем ~/.tg/default)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("accounts", help="список аккаунтов и кто авторизован")
    sub.add_parser("login", help="добавить аккаунт по QR (интерактивно)")

    r = sub.add_parser("read", help="последние сообщения чата (me = Избранное)")
    r.add_argument("chat")
    r.add_argument("--limit", "-n", type=int, default=20)
    r.add_argument("--full", action="store_true", help="текст целиком, с переносами")
    r.add_argument("--no-agent", action="store_true", help="скрыть сообщения агента")

    s = sub.add_parser("send", help=f"отправить с пометкой «{MARK}»")
    s.add_argument("chat")
    s.add_argument("text", nargs="?", help="текст; '-' — из stdin")
    s.add_argument("--attach", help="приложить файл (текст станет подписью)")

    dl = sub.add_parser("download", help="скачать файл из сообщения")
    dl.add_argument("chat"); dl.add_argument("msg_id", type=int)
    dl.add_argument("dir", nargs="?", default=".")

    d = sub.add_parser("dialogs"); d.add_argument("--limit", type=int, default=30)
    se = sub.add_parser("search"); se.add_argument("query"); se.add_argument("--limit", type=int, default=10)
    ch = sub.add_parser("channel"); ch.add_argument("channel"); ch.add_argument("--limit", type=int, default=10)
    co = sub.add_parser("comments"); co.add_argument("channel")
    co.add_argument("--post", type=int, default=-1); co.add_argument("--limit", type=int, default=20)
    i = sub.add_parser("info"); i.add_argument("channel")
    # --account и после команды: `tg login --account X` == `tg --account X login`
    for sp in sub.choices.values():
        sp.add_argument("--account", "-a", default=argparse.SUPPRESS,
                        help="аккаунт (см. tg --help)")
    return p


async def main():
    args = build_parser().parse_args()
    SESSIONS.mkdir(parents=True, exist_ok=True, mode=0o700)
    if args.cmd == "accounts":
        return await cmd_accounts(args)
    if args.cmd == "login":
        session_path(args.account)
        return await cmd_login(args)
    with SessionLock(args.account):
        c = await connect(args.account)
        try:
            await globals()[f"cmd_{args.cmd}"](c, args)
        finally:
            await c.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
