# Rocky Linux на физическом сервере и установка Dorado Lab

Для сервера с QLogic ISP2532 используйте `Rocky-9.9-Dorado-FC-x86_64.iso`. Это установочный диск Rocky Linux 9.9 Minimal со штатной Anaconda и каталогом `/Dorado` для установки после первой загрузки. Каталог содержит Dorado Lab, панель и подписанные пакеты ядра ELRepo с модулями FC target. Флешка содержит также репозиторий Rocky и прошивку для QLogic. Установку можно провести без сети. [Исходный образ Rocky Linux](https://download.rockylinux.org/pub/rocky/9/isos/x86_64/)

## Установка на ADATA SU650

1. В меню F12 платы Gigabyte выберите Transcend. Если видны две строки этой флешки, для новой установки выберите UEFI. В меню Rocky выберите **Test this media & install Rocky Linux**. Затем выберите язык.
2. В разделе **Место установки / Installation Destination** отметьте **только SATA SSD ADATA SU650, 111,8 GiB**. Transcend 16GB служит источником установки. Имена вида `sda` могут измениться между загрузками.
3. Выберите автоматическую разметку. Чтобы передать Rocky весь SSD с прежними разделами, отметьте **Я хочу освободить дополнительное пространство / I would like to make additional space available** и нажмите **Готово / Done**. В окне **Reclaim Space** сверьте модель ADATA, выберите **Delete all**, затем **Reclaim space**. Для пустого SSD достаточно автоматической разметки. Начало установки применяет разметку и уничтожает прежнее содержимое выбранного SSD. [Выбор разделов в Anaconda](https://docs.rockylinux.org/teams/testing/documentation/qa_test_cases/Testcase_Storage_Volume_Resize/)
4. В разделе сети включите порт управления и задайте DHCP или статический адрес. Создайте пользователя с правами администратора, запомните его имя. Нажмите **Начать установку / Begin Installation**. После завершения извлеките флешку при перезагрузке и загрузитесь с ADATA.

## Установка Dorado и модулей с той же флешки

Загрузите установленную Rocky с ADATA, войдите своим пользователем и снова вставьте установочную флешку. При первоначальной загрузке с USB открывается Anaconda. Следующие команды выполняются из установленной системы.

```bash
sudo mkdir -p /mnt/rocky
sudo mount -o ro LABEL=Rocky-9-9-x86_64-dvd /mnt/rocky
sudo bash /mnt/rocky/Dorado/install.sh v6
```

Для нового Dorado6000 V3 укажите `v3` в последней команде. При повторной установке с уже созданным массивом запустите скрипт без аргумента. Во время установки скрипт проверяет контрольные суммы файлов и RPM-подписи, запускает Dorado в режиме `sim`, устанавливает прошивку `ql2500_fw.bin` и ELRepo `kernel-lt 6.1.194-1.el9.elrepo.x86_64`. Он проверяет наличие модулей, их зависимости и запись GRUB. [Ключи подписи ELRepo](https://elrepo.org/wiki/doku.php?id=key)

Для первичной проверки выделенного FC-сервера перезагрузитесь и выберите в GRUB пункт с **6.1.194-1.el9.elrepo.x86_64**. Предыдущий выбор ядра по умолчанию сохраняется. Если GRUB скрыт, нажимайте Esc при начале загрузки с SSD. Для возврата выберите ядро Rocky 5.14. ELRepo не подписывает `kernel-lt` для штатной политики UEFI Secure Boot. При обязательном Secure Boot потребуется ядро, которому доверяет прошивка. [Пояснение ELRepo по Secure Boot](https://elrepo.org/wiki/doku.php?id=secureboot)

```bash
uname -r
sudo modprobe tcm_qla2xxx
modinfo -F filename tcm_qla2xxx
sudo /usr/local/sbin/dorado-lab probe
```

Физический FC target настраивается для выделенной HBA, когда известны WWPN её портов и WWPN инициатора. Параметр `qlini_mode` влияет на все порты драйвера. После проверки, что сервер загружается с SATA и через QLogic нет нужных инициаторных подключений, можно применить режим target к отдельной записи GRUB следующей командой.

```bash
sudo grubby --update-kernel=/boot/vmlinuz-6.1.194-1.el9.elrepo.x86_64 --args=qla2xxx.qlini_mode=disabled
```

Загрузитесь ещё раз с этого ядра, проверьте `cat /sys/module/qla2xxx/parameters/qlini_mode` и настройте `mode=lio`, реальные WWPN и доступ инициатора по [инструкции LIO](INSTALL.ru.md). Возврат аргумента выполняется через `sudo grubby --update-kernel=/boot/vmlinuz-6.1.194-1.el9.elrepo.x86_64 --remove-args=qla2xxx.qlini_mode=disabled` и перезагрузку.

## Установка приложения на уже установленный Rocky

В примерах замените `ADMIN` именем созданного пользователя, `SERVER` — IP сервера. В консоли Rocky адреса показывает `ip -br -4 addr`.

При использовании полного образа с каталогом `/Dorado` переходите к разделу панели. Для установки одного приложения на существующем Rocky скопируйте `Dorado-Lab-Postdeploy-Rocky9.sh` с Mac по SSH. Для сервера без сетевой связи перенесите тот же файл на обычной флешке.

```bash
scp ~/Downloads/Dorado-Lab-Postdeploy-Rocky9.sh ADMIN@SERVER:~/
```

На Rocky выполните **одну** команду. Для Dorado V6 (T35) используйте первую, для Dorado6000 V3 (T10) — вторую.

```bash
sudo bash ~/Dorado-Lab-Postdeploy-Rocky9.sh v6
# или
sudo bash ~/Dorado-Lab-Postdeploy-Rocky9.sh v3
```

Если на сервер уже скопирован исходный репозиторий с `deploy/postdeploy-rocky9.sh`, выполните из его корня `sudo bash deploy/postdeploy-rocky9.sh v6` или укажите `v3`. Обе формы установки используют один скрипт развёртывания.

Скрипт проверяет целостность вложенного архива и наличие пакетов Rocky. Если все зависимости установлены, сеть не требуется. Если каких-то пакетов нет, скрипт вызывает DNF. Без доступа к репозиториям подключите установочную флешку после загрузки с SSD, выполните `lsblk -o PATH,MODEL,TRAN,FSTYPE,LABEL,SIZE`, найдите том Transcend с файловой системой `iso9660` и смонтируйте **указанный для него путь** в `/mnt/rocky` в режиме чтения. Например, в командах ниже замените `/dev/ИСТОЧНИК` найденным путём.

```bash
sudo mkdir -p /mnt/rocky
sudo mount -o ro /dev/ИСТОЧНИК /mnt/rocky
ls /mnt/rocky/Minimal/repodata/repomd.xml
```

При повторном запуске для существующей конфигурации `sim` опустите аргумент профиля. Службы перезапустятся. Состояние хранится в `/var/lib/dorado`. Скрипт останавливается при обнаружении ранее настроенного LIO. Профиль пустого массива можно сменить в панели.

## Панель и HBA

На сервере проверьте службы и прочтите пароль панели в своей консоли.

```bash
systemctl is-active dorado-lab dorado-monitor
sudo cat /var/lib/dorado/monitor.password
```

С Mac откройте туннель, оставьте окно SSH открытым и перейдите в браузере на `https://127.0.0.1:8443/`. Для проверки самоподписанного сертификата отпечаток на сервере показывает `sudo openssl x509 -in /var/lib/dorado/cert.pem -noout -fingerprint -sha256`.

```bash
ssh -N -L 127.0.0.1:8443:127.0.0.1:8443 ADMIN@SERVER
```

При первой установке массив работает в режиме `sim`. Работают REST API на `127.0.0.1:8088`, панель и моделирование LUN. Для реального ввода-вывода через QLogic ISP2532 нужны поддержка FC target в ядре, WWPN платы и инициатора, настройка LIO и проверка обнаружения LUN на отдельном узле. Первичная проверка в Rocky выполняется командами ниже.

```bash
sudo /usr/local/sbin/dorado-lab probe
modinfo qla2xxx
modinfo tcm_qla2xxx
```

На проверенном ISO Rocky 9.9 установочное ядро имеет версию `5.14.0-741.22.1.el9_9.x86_64`. RPM `kernel-modules` содержит `qla2xxx`, а `kernel-modules-core` содержит `iscsi_target_mod` и `target_core_file`. Файл `tcm_qla2xxx.ko` отсутствует в комплектах модулей на этом ISO, включая `kernel-modules-extra`. Обнаружение платы в системе ещё не подтверждает возможность экспорта LUN по FC. Версию загруженного ядра показывает `uname -r`.

В тестовой x86_64 ВМ загрузили ядро из RPM этого носителя. С параметром `qla2xxx.qlini_mode=disabled` загрузились `qla2xxx`, `tcm_qla2xxx`, `target_core_file` и `iscsi_target_mod`. В configfs удалось создать каталог фабрики `target/qla2xxx`. PCI-алиас драйвера соответствует `1077:2532`. Для проверки входа инициатора и чтения или записи LUN нужна физическая HBA. Настройки выделенной HBA и подключение Cinder описаны в [инструкции по LIO](INSTALL.ru.md) и [руководстве по Cinder](CINDER.ru.md).

## Сборка такого же носителя

На Linux понадобятся `xorriso`, `isomd5sum`, GNU coreutils и исходный Rocky Linux 9.9 Minimal x86_64. В каталог `rpms` положите четыре RPM ядра версии `6.1.194-1.el9.elrepo.x86_64` и открытый ключ `RPM-GPG-KEY-v2-elrepo.org`. Имена и контрольные суммы исходных файлов перечислены в [манифесте ELRepo](../media/rocky-fc-rpms.sha256). [Архив пакетов](https://mirror.rc.usf.edu/elrepo/archive/kernel/el9/x86_64/RPMS/) · [Ключ подписи](https://elrepo.org/wiki/doku.php?id=key)

Из корня репозитория выполните команду, указав свободное имя выходного файла. Сборщик добавляет каталог Dorado, переносит настройки BIOS и UEFI с оригинала и запускает проверку носителя. SHA-256 новой сборки выводится в конце.

```bash
bash media/build-rocky-fc.sh ./Rocky-9.9-x86_64-minimal.iso ./rpms ./rocky-dorado-fc.iso
```
