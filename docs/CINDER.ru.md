# Cinder и данные панели

## Сеть управления и сеть хранения

В **Сеть → Cinder** панель показывает адрес REST, порт и заданные порталы. В `initialize_connection` драйвер через REST на TCP 8088 подготавливает назначение хосту и возвращает порталы, IQN и номер LUN либо WWPN и номер LUN. На гипервизоре `os-brick` подключает диск к хосту. Путь ввода-вывода идёт от гипервизора к LIO через TCP 3260 или FC. Для локального копирования образа Glance узлу Cinder нужен собственный доступ по iSCSI или FC и разрешённый инициатор.

[Схема подключения, проверка сеансов, настройка Ethernet и примеры конфигурации](NETWORK.ru.md#кто-подключает-том). Вкладка **iSCSI** показывает активные входы, доступные через ACL LIO. Наличие обоих путей проверьте на самом инициаторе.

## Поколения Dorado и версии драйверов

В [матрице Cinder](https://docs.openstack.org/cinder/2026.1/reference/support-matrix.html) для Huawei Dorado перечислены V3 и V6 с FC и iSCSI. Для обоих профилей используется `<Product>Dorado</Product>` по [документации Huawei в Cinder](https://docs.openstack.org/cinder/2025.1/configuration/block-storage/drivers/huawei-storage-driver.html). В `GET system` эмулятор возвращает `PRODUCTNAME=Dorado` и выбранную `PRODUCTVERSION`.

| Профиль | Ориентир версии | PRODUCTVERSION | Операции копирования |
|---|---|---|---|
| `v3` | Dorado6000 V3, eStor T10 | `V300R003C00` | LUNCopy, запуск задания и проверка статуса 40 |
| `v6` | Dorado V6, eStor T35 6.1.2 | `V600R005C11` | ClonePair, создание пары и синхронизация |

В изученных исходниках `huawei_utils.is_support_clone_pair` сравнивает версию с `SUPPORT_CLONE_PAIR_VERSION = "V600R003C00"`. Это порог выбора ClonePair. Минимальную прошивку физического массива для конкретной сборки Cinder по нему определить нельзя. T10 и T35 служат ориентирами для строк версии. Эмулятор не загружает их прошивки или лицензии.

| Источник | Версия классов Huawei FC и iSCSI | V3 | V6 | Вариант XML iSCSI |
|---|---|---|---|---|
| [Upstream 2025.1 Epoxy](https://github.com/openstack/cinder/tree/6cefd2f133d10627a667d56d806d4ca40534a6cb/cinder/volume/drivers/huawei) | 2.0.9 | FC и iSCSI | FC и iSCSI | `--epoxy` |
| [Upstream 2025.2 Flamingo](https://github.com/openstack/cinder/tree/1969502dde40f8936c291f2eacb1af2bc3b1620c/cinder/volume/drivers/huawei) | 2.0.9 | FC и iSCSI | FC и iSCSI | `--epoxy` |
| [Upstream 2026.1 Gazpacho](https://github.com/openstack/cinder/tree/59d3f9a11cfa0880eae66136802acd14f1585054/cinder/volume/drivers/huawei) | 2.0.9 | FC и iSCSI | FC и iSCSI | `--epoxy` |
| [Upstream 2026.2 Hibiscus](https://github.com/openstack/cinder/tree/2b9ca942d92a8f1ad0eb1efd5b9b4ccaca01de17/cinder/volume/drivers/huawei) | 2.0.9 | FC и iSCSI | FC и iSCSI | `--epoxy` |
| PVS | 26.2.0 | FC и iSCSI | FC и iSCSI | Стандартный |
| KeyStack 2025.2.2 Caracal | 2.7.RC3 | FC и iSCSI | FC и iSCSI | Стандартный |
| KeyStack 2026.2 | 25.4.0 | FC и iSCSI | FC и iSCSI | Стандартный |

Итого 28 комбинаций в режиме `sim`. Указаны значения `driver.VERSION`. [Релиз OpenStack](https://releases.openstack.org/) и номер пакета Cinder имеют собственную нумерацию. Для двух KeyStack в тестовую среду Epoxy подставлялся только каталог драйвера Huawei соответствующей поставки. Полный дистрибутив KeyStack не разворачивался. Таблица в панели отражает испытания и не определяет подключённый клиент по сети. Для реальной СХД требуется сверка точных версий с вендором.

## С чем выполнялась сверка

Тест `tests/cinder_smoke.py` вызывает `get_volume_stats(refresh=True)`, `create_volume`, `initialize_connection` и `terminate_connection` настоящих классов HuaweiFCDriver и HuaweiISCSIDriver. Панель получает сведения из того же массива, что и драйвер. Тест отдельно входит на HTTPS-сервер наблюдателя и сверяет его JSON `GET /api/state` с ответами Cinder. Между шагами принудительно выполняется один такт сбора, без ожидания очередных трёх секунд.

| Поле драйвера | Поле наблюдателя | Смысл |
|---|---|---|
| `system.PRODUCTVERSION`, `system.PRODUCTNAME` | `profiles[profile].version`, `product` | Сверены с признаком `is_dorado_v6` и запросами копирования драйвера |
| `pools[].pool_name`, `location_info` | `pool`, `device` | Пул и серийный номер массива |
| `total_capacity_gb` | `pool_stats.total_capacity_gb` | Лимит пула в ГиБ |
| `free_capacity_gb` | `pool_stats.free_capacity_gb` | Лимит минус объём LUN и снимков |
| `provisioned_capacity_gb` | `pool_stats.provisioned_capacity_gb` | PVS возвращает сумму логических размеров LUN без снимков. В проверенном Epoxy поле отсутствует, для панели сумма вычисляется из каталога |
| `thin_provisioning_support`, `thick_provisioning_support` | Одноимённые поля `pool_stats` | Для обоих драйверов true и false соответственно |
| `provider_location.huawei_lun_id` | `volumes[].id` | Внутренний ID объекта. В интерфейсе это «ID объекта» |
| `provider_location.huawei_lun_wwn` | `volumes[].wwn` | WWN диска |
| `provider_location.huawei_sn` | `device` | В проверенном PVS есть, в Epoxy отсутствует |
| `volume_id` | `volumes[].uuid` | UUID извлекается из DESCRIPTION, если записан. Проверяется при наличии. В ответе подключения Epoxy UUID присутствовал, в PVS мог отсутствовать |
| FC `target_lun` и iSCSI `target_luns[]` | `volumes[].paths[].target_lun`, `slot` | Номер предъявляемого SCSI LUN. Внутренний ID может отличаться |
| FC `target_wwn` | `paths[].target_wwn` | WWPN целевого порта. Не путайте с WWN диска |
| FC `initiator_target_map` | `paths[].initiator` и `target_wwn` | Сверяются конкретные пары инициатора и target |
| iSCSI `target_portals`, `target_iqns`, `target_luns` | `paths[].target_portal`, `target_iqn`, `target_lun` | В multipath-тесте сравниваются тройки полей каждого пути |

Например, при лимите 32 ГиБ, одном томе 1 ГиБ и одном его снимке 1 ГиБ в пуле остаётся 30 ГиБ, а объём предоставленных томов составляет 1 ГиБ. Свободное место файловой системы `free_disk` измеряется отдельно и зависит от sparse-файлов и reflink. Для CLI Cinder используется ГиБ, в REST поле `CAPACITY` содержит число 512-байтных секторов, в JSON панели `size` задан в байтах.

У интерфейса собственные источники данных. История берётся из атомарно записанного каталога, `up` означает успешное TCP-подключение к адресу REST. Для FC в `lio` сведения о контроллере, PCI ID, WWPN, скорости и состоянии берутся из sysfs. Для iSCSI проверяется `enable` группы LIO. Другой источник этих значений — явно маркированная симуляция. Показанные пути рассчитаны по назначению, группам и спискам инициаторов. Проверка реальных сессий и переключения путей выполняется на хосте.

### Что не выводится как подтверждённая возможность

В PVS получены `multiattach=True`, `discard=True` в параметрах подключения, варианты `dedup` и `compression` со значениями true и false, а также флаг групповых снимков. В Epoxy также есть флаги групповых операций. Это сведения от драйверов. Они не подтверждают реализацию соответствующих операций эмулятором. В частности, явная попытка включить сжатие или дедупликацию отклоняется. В тесте Epoxy сообщил коэффициент переподписки 20.0, PVS — 1.0. Панель не умножает физическую или логическую ёмкость на эти значения. Статусов Nova, имени проекта, реальных IOPS, задержки, RAID, состояния отдельных физических дисков и идентификации пользователя в журнале нет.

## Подключение тестового backend

В режиме `sim` можно тестировать вызовы драйверов. Для реального подключения тома подготовьте `lio` и доступные инициатору адреса, см. [руководство](INSTALL.ru.md). На узле массива сгенерируйте отдельный XML. Подставьте адрес управления. Для проверенных upstream 2025.1–2026.2 с iSCSI добавьте `--epoxy` для списка адресов через точку с запятой и `TargetPortGroup="Dorado-iSCSI"`. В варианте PVS и KeyStack адреса разделяются пробелами. Для FC замените протокол на `FC`.

```bash
sudo /usr/local/sbin/dorado-lab xml --protocol iSCSI --address 192.0.2.10 --output /run/dorado.xml
```

В Docker аналогичная команда выполняется в контейнере `array`.

```bash
docker compose exec array python3 -B -m dorado xml --protocol FC --address 127.0.0.1 --output /tmp/dorado.xml
docker compose cp array:/tmp/dorado.xml ./dorado.xml
chmod 600 ./dorado.xml
docker compose exec array rm /tmp/dorado.xml
```

XML содержит пароль REST. Перенесите его защищённым способом в `/var/lib/cinder/dorado.xml` внутри тестового `cinder-volume`. Для пользователя службы нужна записываемая копия с режимом 0600. Используйте постоянное размещение и override при установке через Kolla. Добавьте `dorado` в список `enabled_backends`, сохраните другие записи. Пример секции [dorado.conf.example](../deploy/dorado.conf.example) приведён для iSCSI. Для FC укажите `cinder.volume.drivers.huawei.huawei_driver.HuaweiFCDriver`. Избегайте двойного учёта ёмкости одного пула при нескольких backend.

После применения конфигурации к тестовой службе убедитесь, что драйвер видит DoradoPool. В отдельном лабораторном облаке тип создаётся один раз.

```bash
openstack volume service list
openstack volume backend pool list --long
openstack volume type create --property volume_backend_name=DoradoLab dorado-test
openstack volume create --size 1 --type dorado-test dorado-probe
openstack volume show dorado-probe
```

Дождитесь `available`. Отдельный сценарий для уже настроенного тестового проекта создаёт свой том, снимок, том из снимка, клон и увеличивает клон до 2 ГиБ. Используются уникальные имена и проверка `volume_backend_name`. Нужны квоты и место для промежуточных копий. Без `--keep` сценарий удаляет только свои объекты по UUID. Том из ручного примера остаётся, его следует удалить отдельно по проверенному UUID.

```bash
python3 tests/openstack_trial.py --type dorado-test
```

Проверьте реальные пути на compute до начала ввода-вывода. Для отключения сначала завершите I/O и размонтируйте файловые системы в госте, отсоедините том через OpenStack, затем удалите ненужные снимки и тома. Не правьте `array.json` вручную.
