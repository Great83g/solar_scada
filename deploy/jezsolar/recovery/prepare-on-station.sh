#!/usr/bin/env bash
# Run as the station operator from the SCADA checkout.
set -euo pipefail
umask 077

repo=$(git rev-parse --show-toplevel)
rev=$(git -C "$repo" rev-parse --verify "${1:-FETCH_HEAD}^{commit}")
state="$HOME/jezsolar-recovery-build"
src="$state/src-$rev"
mkdir -p "$state"
exec 9>"$state/prepare.lock"
if ! flock -n 9; then
    echo "Подготовка уже запущена. Ход работы: $state/latest/output.log"
    exit 0
fi
command -v codex >/dev/null
if [[ ! -d "$src/.git" ]]; then
    staging=$(mktemp -d "$state/checkout.XXXXXXXX")
    git init -q "$staging"
    git -C "$staging" fetch -q --depth=1 --no-tags "$repo" "$rev"
    git -C "$staging" -c advice.detachedHead=false checkout -q --detach FETCH_HEAD
    mv -T "$staging" "$src"
fi
for file in docs/jezsolar-server-outage-recovery.md dashboard/management/commands/{reconcile_jezsolar,import_jezsolar_meteo}.py; do
    [[ -f "$src/$file" ]] || { echo "Отсутствует в выбранной ревизии: $file" >&2; exit 1; }
done

# Keep local drafts private and separate from versioned source.
run=$(mktemp -d "$state/run.XXXXXXXX")
mkdir "$run/device-tests"
: > "$run/source-dirs"
for origin in /tmp/jezsolar-recovery.*; do
    [[ -d "$origin" && ! -L "$origin" && -O "$origin" && -r "$origin" ]] || continue
    printf '%s\n' "$origin" >> "$run/source-dirs"
    dest="$run/device-tests/${origin##*/}"
    mkdir "$dest"
    while IFS= read -r -d '' file; do
        relative=${file#"$origin/"}
        install -D -m 0600 -- "$file" "$dest/$relative"
    done < <(find "$origin" -maxdepth 2 -name node_modules -prune -o -type f -uid "$(id -u)" -readable \( -name '*.mjs' -o -name '*.js' -o -name '*.cjs' -o -name '*.py' -o -name '*.sh' \) -print0)
done
ln -sfnT "$run" "$state/latest"
cat > "$run/task.txt" <<'TASK'
Заверши работу на реальном Academ-ai по docs/jezsolar-server-outage-recovery.md. Текущий рабочий каталог — отдельная постоянная копия исходников нужной ревизии. В ней уже есть reconcile_jezsolar, import_jezsolar_meteo и схема. Создай рабочий комплект для установки обоих источников в этой копии. Папку install-ready предстояло создать. Сам собери её содержимое. Итогом должен быть проверенный установочный скрипт по постоянному пути.

В ~/jezsolar-recovery-build/latest/source-dirs перечислены доступные временные каталоги предыдущих испытаний. В соседнем device-tests лежат копии локальных скриптов, в том числе huawei-com2.mjs, если он сохранился. Используй их как исходный материал для штатного авторизованного экспорта, проверь параметры, зависимости, файлы и серийные номера. Для Ammonit используй существующий импортёр суточной статистики. Если черновиков нет, реализуй получение самостоятельно через обычные права чтения и поддерживаемую выгрузку самих приборов. Доступ к обоим настроен в ~/.config/jezsolar-archive-access.json. Не выводи учётные данные, cookies или токены в журнал и не помещай их в репозиторий. История испытаний и отсутствие старой сборки сами по себе не повод остановиться.

Переиспользуй проверенные данные и результаты; не запускай второй параллельный экспорт. До установки проверь на изолированной БД реальную загрузку обоих архивов, повтор без дублей, один временно недоступный прибор и дозагрузку при следующем запуске, включая неполные сутки. Обеспечь независимый текущий опрос. Если на рабочем релизе ещё нет команды Django, включи нужный код и схему в комплект. Служба должна работать со своим пользователем, доступными ему учётными данными и постоянными путями без /tmp. Подготовь или проверь таймер после загрузки сервера и повторную сверку. Ради теста рабочий сервер не перезагружай.

Для системной установки подготовь одну команду sudo для оператора. Включи в установщик проверку запуска службы, состояния таймера и результата по обоим приборам. Укажи точный проверенный постоянный путь. Отдельно укажи, что уже проверено и что потребует sudo. При реальной неустранимой ошибке укажи этап и полученную ошибку без секретов.
TASK
: > "$run/output.log"
nohup bash -c '
    codex exec --approve-for-me -C "$1" -o "$2/result.txt" - 9>&-
    result=$?
    echo "Подготовка завершилась с кодом $result. Итоговый ответ: $2/result.txt"
    exit "$result"
' _ "$src" "$run" < "$run/task.txt" > "$run/output.log" 2>&1 &
pid=$!
# The background process retains the lock, including after PuTTY disconnects.
exec 9>&-
echo "Подготовка запущена. После переподключения: tail -n 25 ~/jezsolar-recovery-build/latest/output.log"
tail --pid="$pid" -n 12 -F "$run/output.log"
wait "$pid"
