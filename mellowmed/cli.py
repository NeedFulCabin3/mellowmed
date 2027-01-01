import argparse
import getpass
import secrets

from .auth import ROLES, Auth
from .db import load_config, save
from .hospital import report, simulate_month
from .org import chart
from .session import Session
from .web import serve
from .sim import TIERS, render, simulate


def transfer_arg(value):
    hours, bed_type = value.split(":")
    return float(hours), bed_type


def setup(auth):
    if auth.ready() and auth.login(getpass.getpass("Current boss password: ")) != "boss":
        print("Only the boss can change passwords.")
        return False
    print("Set a password for each role (6+ characters). Press Enter to have one made.")
    passwords = {}
    for role in ROLES:
        passwords[role] = getpass.getpass(f"  {role}: ")
        if not passwords[role]:
            passwords[role] = secrets.token_urlsafe(6)
            print(f"    generated for {role}: {passwords[role]}   (write it down now)")
    try:
        auth.set_passwords(passwords)
    except ValueError as error:
        print(f"Not saved: {error}. Run setup again.")
        return False
    return True


def play(seed, per_day):
    auth = Auth()
    if not auth.ready() and not setup(auth):
        return
    session = Session(seed, per_day)
    try:
        while True:
            password = getpass.getpass("\nPassword (Enter to quit): ")
            if not password:
                return
            try:
                role = auth.login(password)
            except PermissionError as error:
                print(error)
                continue
            if not role:
                print("Wrong password.")
                continue
            print(f"Signed in as {role}. Type help.")
            while True:
                line = input(f"{role} | {session.clock()}> ").strip()
                if line == "quit":
                    return
                if line == "logout":
                    break
                print(session.command(role, line))
    except (EOFError, KeyboardInterrupt):
        print()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="mellowmed")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="simulate one patient")
    run.add_argument("--case", help="case key; random if omitted")
    run.add_argument("--seed", type=int, default=1)
    run.add_argument("--tier", choices=TIERS)
    run.add_argument("--transfer", type=transfer_arg, metavar="HOURS:BEDTYPE")
    run.add_argument("--db", default="mellowmed.db", help="SQLite output (overwritten)")
    month = sub.add_parser("month", help="run the whole hospital with money flows")
    month.add_argument("--seed", type=int, default=1)
    month.add_argument("--days", type=int, default=30)
    month.add_argument("--per-day", type=float, default=28, help="average patient arrivals a day")
    month.add_argument("--payday", type=int, default=30, help="salary release day in each 30 days")
    month.add_argument("--ask", action="store_true", help="you approve reorders and payroll")
    month.add_argument("--db", default="mellowmed_month.db")
    live = sub.add_parser("play", help="sign in and run the hospital interactively")
    live.add_argument("--seed", type=int, default=1)
    live.add_argument("--per-day", type=float, default=28)
    web = sub.add_parser("web", help="open the hospital in your browser")
    web.add_argument("--seed", type=int, default=1)
    web.add_argument("--port", type=int, default=8000)
    sub.add_parser("setup", help="set the department passwords")
    sub.add_parser("cases", help="list the case templates")
    sub.add_parser("org", help="show departments, heads and members")
    args = parser.parse_args(argv)

    if args.command == "cases":
        for key, c in load_config()["cases"].items():
            print(f"{key:<18} {c['name']:<28} {c['channel']:<4} {c['bed'] or '-'}")
        return
    if args.command == "play":
        if args.per_day <= 0:
            parser.error("--per-day must be above 0")
        return play(args.seed, args.per_day)
    if args.command == "web":
        return serve(Auth(), Session(args.seed), args.port)
    if args.command == "setup":
        return setup(Auth())
    if args.command == "org":
        for key, people in chart(load_config()).items():
            level = people[0][3]
            indent = {"head": "", "sub-head": "  ", "member": "      "}[level]
            title = "" if level == "member" else key.split(":")[0]
            print(f"{indent}{level:<9} {', '.join(p[0] for p in people):<34} {title}")
        return
    if args.command == "month":
        if args.days < 1 or args.per_day <= 0 or not 1 <= args.payday <= 30:
            parser.error("need --days >= 1, --per-day > 0 and --payday from 1 to 30")
        approve = (lambda q: input(f"{q} [Y/n] ").strip().lower() != "n") if args.ask else None
        result = simulate_month(args.seed, args.days, args.per_day, args.payday, approve, agents=True, ai=True)
        save(args.db, result)
        print(report(result))
        print(f"\nSaved to {args.db}")
        return
    try:
        result = simulate(args.case, args.seed, args.tier, args.transfer)
    except (ValueError, RuntimeError) as error:
        parser.error(str(error))
    save(args.db, result)
    print(render(result))
    print(f"\nSaved to {args.db}")
