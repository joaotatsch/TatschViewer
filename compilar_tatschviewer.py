# -*- coding: utf-8 -*-
"""
Script de Compilação Automatizada do TatschViewer 2.0.
Empacota a aplicação utilizando a especificação enxuta TatschViewer.spec,
excluindo dependências científicas pesadas não utilizadas pelo visualizador.
"""
import os
import sys
import subprocess


def verificar_pyinstaller() -> bool:
    """Verifica se o PyInstaller está disponível no ambiente atual do Python."""
    try:
        import PyInstaller  # noqa: F401
        print("[COMPILAÇÃO] PyInstaller já está instalado no ambiente.")
        return True
    except ImportError:
        print("[COMPILAÇÃO] PyInstaller não encontrado. Tentando instalar via pip...")
        try:
            subprocess.run([sys.executable, "-m", "pip", "install", "pyinstaller"], check=True)
            print("[COMPILAÇÃO] PyInstaller instalado com sucesso!")
            return True
        except Exception as e:
            print(f"[COMPILAÇÃO] Falha crítica ao instalar PyInstaller: {e}")
            return False


def compilar_aplicativo() -> None:
    """Executa o PyInstaller a partir do arquivo declarativo TatschViewer.spec."""
    if not verificar_pyinstaller():
        print("[COMPILAÇÃO] Erro: Não foi possível configurar o PyInstaller.")
        sys.exit(1)

    print("\n" + "=" * 70)
    print("[COMPILAÇÃO] Iniciando empacotamento enxuto do TatschViewer...")
    print("=" * 70)

    comando = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "TatschViewer.spec",
    ]

    print(f"\n[COMPILAÇÃO] Executando comando:\n{' '.join(comando)}\n")

    try:
        subprocess.run(comando, check=True)
        print("\n" + "=" * 70)
        print("[SUCESSO] O TatschViewer foi compilado com êxito!")
        print("A pasta standalone está localizada em:")
        print(f" -> {os.path.abspath('dist/TatschViewer')}")
        print("=" * 70 + "\n")
    except subprocess.CalledProcessError as e:
        print(f"\n[ERRO] Falha no processo de compilação. Código de retorno: {e.returncode}")
        sys.exit(e.returncode)


if __name__ == "__main__":
    compilar_aplicativo()
