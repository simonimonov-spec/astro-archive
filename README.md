# Astro Archive Beta 2

Astro Archive подрежда и пази астрономическите снимки: кадри, стакове и материали от телескопа или от програмите за обработка. Работи като файлов мениджър за астрономи — с архиви, групи, проверка на качеството на кадрите и автоматизации.

## Какво е новото в Beta 2

- **Нов прозорец.** Програмата вече не се отваря в браузър. Има собствен прозорец с лента горе, архив и групи отстрани и инструменти като отделни прозорци в работното поле.
- **По-бърза основа.** Търсенето, четенето на FITS, хистограмите, анализът на кадрите, подравняването и решаването на плочи вървят в три библиотеки на Rust (`Rust/Core.dll`, `Archive.dll`, `Imaging.dll`) и в SQLite каталог.
- **Всички функции на Beta 1.4 остават.** Архиви, внос, групи, автоматизации, качество, покритие, GIF, решаване на плочи и плъгини.
- **Обновяване от програмата.** След стартиране програмата проверява за нова версия. При „Изтегли и обнови“ тя изтегля пакета, проверява го, затваря се, обновява се и стартира отново. Архивите, настройките и плъгините остават.
- Beta 2 е отделна програма със свои данни (папка `Data`). Тя не променя инсталация на Beta 1.x.

## Инсталиране

1. Изтегли `AstroArchive2_Beta2_Windows_x64.zip` от [Releases](https://github.com/simonimonov-spec/astro-archive/releases).
2. Разархивирай го в папка, в която можеш да пишеш (например `Документи`).
3. Стартирай `Astro Archive Beta 2.cmd`.

При стартиране се създава пряк път с логото на работния плот, ако там още няма пряк път с това име. Съществуващ пряк път не се променя. Ако преместиш папката на програмата, изтрий стария пряк път и стартирай скрипта от новото място, за да се създаде отново.

Python и библиотеките са вътре в пакета (`.runtime`), нищо друго не се инсталира. Изисква Windows 10/11, 64 бита.

Плъгините се добавят отделно от „Настройки › Плъгини“.

## English

Astro Archive Beta 2 is a file manager for astronomical images, now with its own Qt window and a Rust engine. Download the Windows ZIP from Releases, unpack it and start `Astro Archive Beta 2.cmd`. The program checks for new versions after start and can update and restart itself.

Starting the script creates a desktop shortcut with the application icon if one with that name does not already exist. Existing shortcuts are left unchanged. If you move the application folder, delete the old shortcut and start the script from its new location to create a new one.

## Лиценз

MIT — виж `LICENSE.txt`.
