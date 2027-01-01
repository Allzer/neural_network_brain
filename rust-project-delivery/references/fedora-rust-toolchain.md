# Rust-тулчейн на Fedora без sudo и на медленном канале

Проверено на Fedora 44 с `rust`/`cargo` 1.100.1; версии и `%fedora` подставляй актуальные.

## Когда применять

`rustc`/`cargo` отсутствуют, `sudo` требует пароль, а канал ~50–60 КБ/с на соединение. `rustup-init` плюс загрузка тулчейна больше по объёму, чем набор Fedora RPM, и дольше качает. Все скачивания идут через `curl -fL --retry 5 -C -`; большие RPM запускай в фоне и проверяй `ls -la`.

## Пакеты

Нужны RPM для установленного релиза (`x86_64`):

- `llvm-libs` (нужен `librustc_driver`/`libLLVM.so.22.1`)
- `rust` (даёт `rustc`, `rustdoc`, `librustc_driver-*.so`)
- `rust-std-static`
- `cargo`
- `rustfmt` (даёт `rustfmt`)
- `clippy` (даёт `clippy-driver`, `cargo-clippy`)

URL обычно:
`https://dl.fedoraproject.org/pub/fedora/linux/updates/<release>/Everything/x86_64/Packages/<первая_буква>/<имя>-<версия>.<release>.x86_64.rpm`
(`r/rust-…`, `r/rust-std-static-…`, `r/rustfmt-…`, `c/cargo-…`, `c/clippy-…`, `l/llvm-libs-…`). Проверить наличие и размер: `curl -sI <url> | grep -iE 'HTTP/|content-length'`. `dnf repoquery` на медленном канале может долго обновлять метаданные; прямые URL быстрее.

## Распаковка и окружение

```sh
ROOT="$HOME/.hermes/profiles/glupi/cache/scratch/rust"
mkdir -p "$ROOT/root" && cd "$ROOT"
# ... скачать RPM в $ROOT ...
for f in llvm-libs-*.rpm rust-*.rpm rust-std-static-*.rpm cargo-*.rpm rustfmt-*.rpm clippy-*.rpm; do
  (cd root && rpm2cpio "../$f" | cpio -idmu --quiet) || echo "FAIL $f"
done

RUSTROOT="$ROOT/root"
export LD_LIBRARY_PATH="$RUSTROOT/usr/lib64"
export PATH="$RUSTROOT/usr/bin:$PATH"
export RUSTC="$RUSTROOT/usr/bin/rustc"
rustc --version; cargo --version; rustfmt --version; cargo clippy --version
```

`LD_LIBRARY_PATH`, `PATH` и `RUSTC` экспортируй в каждом вызове terminal (окружение между вызовами не сохраняется). Без `LD_LIBRARY_PATH` `rustc` не находит `librustc_driver-*.so`.

## Cargo на медленном канале

- `cargo fetch` скачивает ВСЕ пакеты из `Cargo.lock`, включая `windows-sys`/`winapi`, и может висеть. Для Linux-проверки достаточно `cargo check`/`cargo test`: cargo докачает только нужные текущей цели крейты. `Cargo.lock` при этом уже создаётся при разрешении зависимостей.
- Профили для тяжёлых крипто-крейтов в `Cargo.toml`:

```toml
[profile.dev]
opt-level = 1
[profile.test]
opt-level = 1
[profile.dev.package."*"]
opt-level = 3
[profile.test.package."*"]
opt-level = 3
```

Это ускоряет `scrypt`/`sha2` в тестах без снижения параметров KDF. `age` по умолчанию считает scrypt с ощутимой стоимостью (~1–2 с на операцию с парольной фразой), поэтому десятки CLI-вызовов в тестах всё равно занимают минуты — запускай `cargo test -- --test-threads=4`.
- После `cargo check` первый запуск `cargo build --release --locked` компилирует зависимости заново под release; закладывай время и не смешивай с параллельным тестовым прогоном.
