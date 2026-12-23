"""Deterministic V1 stack check runner. Shared source of CI and skills."""
import argparse,functools,json,subprocess,sys,re,shlex
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
CHECKS=ROOT/"standards/skills/checks/stack-checks.json"
# CHG-1115: un check puede declarar que corre contra otro repo (target_repo: "owner/nombre").
# Solo ese check queda fuera de la exigencia de correr en el ci.yml del sandbox, y solo
# corre con --root apuntando a un clon de ese repo.
# El repo de la ruta sale del origin de este checkout (sin escribirlo a mano: CHG-1204);
# si no se puede leer, ningún check puede declarar otro repo.
TARGET_REPO=re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}")

def load():return json.loads(CHECKS.read_text(encoding="utf-8"))
def origin_repo(root):
    """owner/nombre del remoto origin de un clon, en minúsculas; None si no hay."""
    try:
        url=subprocess.run(["git","-C",str(root),"remote","get-url","origin"],capture_output=True,
                           text=True,check=False).stdout.strip()
    except OSError:return None
    url=url.rstrip("/").removesuffix(".git")
    parts=re.split(r"[/:]",url)
    return "/".join(parts[-2:]).lower() if len(parts)>=2 and all(parts[-2:]) else None
@functools.lru_cache(maxsize=1)
def route_repo():return origin_repo(ROOT)
def target_repo(check):
    """El repo de destino declarado por el check, o None si es del sandbox (o inválido)."""
    value=check.get("target_repo") if isinstance(check,dict) else None
    if (isinstance(value,str) and TARGET_REPO.fullmatch(value)
            and route_repo() is not None and value.lower()!=route_repo()):
        return value
    return None
def validate_checks(cfg):
    errors=[]
    for item in cfg["checks"].values():
        if "target_repo" in item and target_repo(item) is None:errors.append("TARGET_REPO_INVALID")
    return errors
def validate_ci(cfg,ci_text):
    errors=validate_checks(cfg)
    commands=[]
    for raw in ci_text.splitlines():
        match=re.search(r"\brun:\s*(.+)$",raw)
        if match and match.group(1).strip() not in ("|",">"):
            commands.append(match.group(1).strip())
        elif raw.lstrip().startswith(("python3 ","mvn ","npm ","docker ","npx ")):
            commands.append(raw.strip())
    used=set()
    for line in commands:
        match=re.search(r"stack_checks\.py\s+run\b(.*)",line)
        if match:
            args=shlex.split(match.group(1))
            def get(flag):
                return args[args.index(flag)+1] if flag in args and args.index(flag)+1<len(args) else None
            check=get("--check-id");set_name=get("--set")
            if "||" in match.group(1) or ";" in match.group(1):
                errors.append("COMMAND_DRIFT")  # el CI no puede ignorar el código de salida del runner
                continue
            if check:used.add(check)
            elif set_name in cfg["sets"]:used.update(cfg["sets"][set_name])
    for set_name,checks in cfg["sets"].items():
        for check in checks:
            if check in used:continue
            # Solo un check que declara expresamente otro repo no corre en este ci.yml.
            if target_repo(cfg["checks"].get(check)) is not None:continue
            errors.append("COMMAND_DRIFT")
    for line in commands:
        if "stack_checks.py" in line:continue
        try:tokens=shlex.split(line)
        except ValueError:continue
        for item in cfg["checks"].values():
            argv=item["argv"]
            if len(tokens)>=len(argv) and any(tokens[i:i+len(argv)]==argv for i in range(len(tokens)-len(argv)+1)):
                errors.append("COMMAND_DRIFT")
    return sorted(set(errors))

def root_error(cfg,idents,root):
    """Por qué no se puede correr esta selección con este --root (None si se puede)."""
    for ident in idents:
        repo=target_repo(cfg["checks"][ident])
        if repo is None and "target_repo" in cfg["checks"][ident]:return "TARGET_REPO_INVALID"
        if repo is None and root is not None:return "ROOT_ONLY_FOR_TARGET_REPO"
        if repo is not None and root is None:return "TARGET_ROOT_REQUIRED"
        if repo is not None and (not Path(root).is_dir() or origin_repo(root)!=repo.lower()):
            return "TARGET_ROOT_MISMATCH"
    return None
def run(name,dry_run=False,check_id=None,root=None):
    cfg=load();results=[]
    idents=[check_id] if check_id else cfg["sets"][name]
    error=root_error(cfg,idents,root)
    if error:
        print(json.dumps({"error":error,"checks":idents},ensure_ascii=False));return 2
    base=Path(root).resolve() if root is not None else ROOT
    for ident in idents:
        c=cfg["checks"][ident]
        if dry_run:
            row={"check_id":ident,"argv":c["argv"],"cwd":c["cwd"],"status":c["status"]}
            if target_repo(c):row.update(target_repo=c["target_repo"],root=str(base))
            results.append(row);continue
        try:rc=subprocess.run(c["argv"],cwd=base/c["cwd"],check=False).returncode
        except OSError:rc=127
        results.append({"check_id":ident,"exit_code":rc,"status":c["status"]})
        if rc and c["status"]=="shadow":print(f"::warning title={ident} (sombra)::Check falló con {rc}; sigue en sombra",flush=True)
    print(json.dumps({"results":results},ensure_ascii=False))
    return int(any(x.get("exit_code",0)!=0 and x["status"]=="blocking" for x in results))
def main():
    p=argparse.ArgumentParser();p.add_argument("command",choices=["run","validate"])
    # CHG-1115: los conjuntos salen de la fuente única de checks, no de una lista fija.
    p.add_argument("--set",choices=sorted(load()["sets"]))
    p.add_argument("--root",help="clon del repo que declara el check (target_repo); solo para esos checks")
    p.add_argument("--dry-run",action="store_true");p.add_argument("--check-id");p.add_argument("--ci");a=p.parse_args()
    if a.command=="validate":
        d=load();errs=[x for k,v in d["sets"].items() for x in v if x not in d["checks"]]
        if a.ci:errs+=validate_ci(d,Path(a.ci).read_text(encoding="utf-8"))  # incluye validate_checks
        else:errs+=validate_checks(d)
        print(json.dumps({"findings":errs}));return int(bool(errs))
    if not a.set and not a.check_id:p.error("--set or --check-id required")
    return run(a.set,a.dry_run,a.check_id,a.root)
if __name__=="__main__":sys.exit(main())
