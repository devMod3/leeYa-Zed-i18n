"""Run from the pinned i18n checkout using its uv environment."""
from pathlib import Path
import argparse, hashlib, os, subprocess, sys
from tools.zed_i18n.config import load_project_config, zed_checkout_path
from tools.zed_i18n.ci_release import (apply_universal_localization, apply_distribution_patches,
    patch_remote_server_build, bundle_env, bundle_command, run_bundle_command_with_retry,
    collect_build_assets)
from tools.zed_i18n.distribution import load_distribution_config

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--patch",type=Path,required=True)
    p.add_argument("--arch",choices=("x86_64","aarch64"),default="x86_64")
    p.add_argument("--dist",type=Path,required=True)
    p.add_argument("--prepare-only",action="store_true")
    args=p.parse_args()
    root=Path.cwd()
    config=load_project_config(root)
    zed=zed_checkout_path(root,config)
    marker=zed/".leeya-native-prepared"
    digest=hashlib.sha256(args.patch.read_bytes()).hexdigest()
    distribution_path=root/"config/leeya-distribution.toml"
    data=(root/"config/distribution.toml").read_text().replace("[update]\nenabled = true","[update]\nenabled = false")
    distribution_path.write_text(data)
    distribution=load_distribution_config(distribution_path)
    if marker.exists():
        if marker.read_text().strip()!=digest: raise SystemExit("Parche distinto: usa una nueva carpeta de compilación.")
        print("Reutilizando código ya preparado.")
    else:
        clean=subprocess.check_output(["git","status","--porcelain"],cwd=zed,text=True)
        if clean.strip(): raise SystemExit("El checkout de compilación no está limpio; no se aplicarán cambios encima.")
        apply_universal_localization(root,zed,config)
        subprocess.run(["git","apply","--check",str(args.patch)],cwd=zed,check=True)
        subprocess.run(["git","apply",str(args.patch)],cwd=zed,check=True)
        apply_distribution_patches(zed,distribution)
        patch_remote_server_build(zed,"macos")
        marker.write_text(digest+"\n")
    print("Parche nativo aplicado a Zed-i18n.")
    if args.prepare_only: return
    target=f"{args.arch}-apple-darwin"
    env=bundle_env(zed,"macos",distribution=distribution,release_tag="v1.33.0-i18n.1",repository="LI-NA/zed-i18n",universal=True)
    env.setdefault("CARGO_BUILD_JOBS","2")
    env.pop("ZED_I18N_UPDATE_MANIFEST_URL",None)
    env["ZED_UPDATE_EXPLANATION"]="Actualiza Zed-i18n aplicando de nuevo el parche leeYa."
    run_bundle_command_with_retry("macos",target,bundle_command("macos",args.arch,target),zed,env)
    args.dist.mkdir(parents=True,exist_ok=True)
    collect_build_assets(zed,"macos",args.arch,distribution,args.dist,None)
    print("Paquete:",args.dist)
if __name__=="__main__": main()
