# eSpeak BR NVDA Add-on

## Descrição em Português

Este complemento é uma versão alternativa do eSpeak NG focada no Português Brasileiro.

Você pode baixá-lo aqui: https://github.com/fabiolimace/espeak-br-nvda-addon/releases.

### Como compilar

Clone o repositório com os submódulos (para incluir `espeak-br` e `sonic`):

```bash
git clone --recurse-submodules https://github.com/fabiolimace/espeak-br-nvda-addon.git
```

Para compilar `espeak-ng.dll` (Windows 64 bits, com *Rate Boost* via `libsonic`) e `espeak-ng-data` a partir dos submódulos e gerar o pacote `.nvda-addon` em `dist/`:

- **Windows (x64)**: requer Python 3.9+, CMake e Visual Studio (MSVC).
- **Linux (cross-compile para Windows x64)**: requer Python 3.9+, CMake, `gcc` e `mingw-w64`.

```bash
python3 build.py --compile-espeak
```

Os dicionários estendidos (`ru`/`cmn`/`yue`) são desabilitados por padrão para reduzir o tamanho do pacote (use `--with-extra-dicts` para incluí-los), e os testes C do eSpeak NG podem ser executados no Windows com `--run-tests`.
Para apenas validar manifesto, traduções, ajuda e sintaxe Python sem compilar, execute `python3 build.py --check-only` (os binários compilados não são versionados no Git; para empacotar sem recompilar via `python3 build.py`, sincronize-os antes com `--compile-espeak --sync-addon`).

Consulte também: [`docs/BUILD.md`](docs/BUILD.md) (guia completo de compilação) e [`docs/RELEASE.md`](docs/RELEASE.md) (publicação via GitHub Actions).

### Licença

Este complemento é distribuído sob a licença **GNU General Public License v3.0** (veja [`LICENSE`](LICENSE)). Os drivers de sintetizador são adaptados do NVDA (GNU GPL), e o pacote inclui componentes do `espeak-br` / `espeak-ng` (GPLv3+) e `espeak-ng/sonic` (Apache 2.0).

## Description in English

This add-on is an alternative version of eSpeak NG focused on Brazilian Portuguese.

You can download it here: https://github.com/fabiolimace/espeak-br-nvda-addon/releases.

### Building

Clone the repository with submodules (to include `espeak-br` and `sonic`):

```bash
git clone --recurse-submodules https://github.com/fabiolimace/espeak-br-nvda-addon.git
```

To compile `espeak-ng.dll` (Windows 64-bit, with Rate Boost via `libsonic`) and `espeak-ng-data` from the submodules and package the `.nvda-addon` archive into `dist/`:

- **Windows (x64)**: requires Python 3.9+, CMake, and Visual Studio (MSVC).
- **Linux (cross-compile to Windows x64)**: requires Python 3.9+, CMake, `gcc`, and `mingw-w64`.

```bash
python3 build.py --compile-espeak
```

Extended dictionaries (`ru`/`cmn`/`yue`) are disabled by default to reduce package size (pass `--with-extra-dicts` to include them), and eSpeak NG's CTest unit suite can be run on Windows via `--run-tests`.
To validate manifest, locales, docs, and Python syntax without compiling, run `python3 build.py --check-only` (compiled binaries are not tracked in Git; packaging without `--compile-espeak` requires binaries previously synced locally via `--compile-espeak --sync-addon`).

See also: [`docs/BUILD.md`](docs/BUILD.md) (full build guide), and [`docs/RELEASE.md`](docs/RELEASE.md) (GitHub Actions releases).

### License

This add-on is distributed under the **GNU General Public License v3.0** (see [`LICENSE`](LICENSE)). The synthesizer driver is adapted from NVDA (GNU GPL), and packages include components from `espeak-br` / `espeak-ng` (GPLv3+) and `espeak-ng/sonic` (Apache 2.0).
