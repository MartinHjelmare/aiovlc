# CHANGELOG

<!-- version list -->

## v0.17.6 (2026-12-26)

### Bug Fixes

- Give a login one total time limit ([#439](https://github.com/MartinHjelmare/aiovlc/pull/439),
  [`aac114f`](https://github.com/MartinHjelmare/aiovlc/commit/aac114f10e30f3cc27527b16a8ffbad91a2f0b1e))


## v0.17.5 (2026-12-26)

### Bug Fixes

- Get the stream in step again if data came before a command
  ([#438](https://github.com/MartinHjelmare/aiovlc/pull/438),
  [`3474eef`](https://github.com/MartinHjelmare/aiovlc/commit/3474eef82b2b4ff104a9e36c565093905cc66e78))


## v0.17.4 (2026-12-26)

### Bug Fixes

- Get the stream in step again after output of a command without output
  ([#437](https://github.com/MartinHjelmare/aiovlc/pull/437),
  [`e677379`](https://github.com/MartinHjelmare/aiovlc/commit/e677379eb7bce96963c929ff8512b2b6a19d6fef))

- Keep a login on one connection ([#436](https://github.com/MartinHjelmare/aiovlc/pull/436),
  [`17386e0`](https://github.com/MartinHjelmare/aiovlc/commit/17386e06c4a6293d595df0bef6bd84813c282fa7))


## v0.17.3 (2026-12-26)

### Bug Fixes

- Get the stream in step again after output that can not be parsed
  ([#430](https://github.com/MartinHjelmare/aiovlc/pull/430),
  [`0b34fda`](https://github.com/MartinHjelmare/aiovlc/commit/0b34fdaf5fd067d4e8b5e176d145d16127cbfdc7))

- Parse status with a line break in the input location
  ([#435](https://github.com/MartinHjelmare/aiovlc/pull/435),
  [`514e9fb`](https://github.com/MartinHjelmare/aiovlc/commit/514e9fb34bc91585cf1905f4fe667df69d0f0dbc))


## v0.17.2 (2026-12-26)

### Bug Fixes

- Refuse a command before login ([#432](https://github.com/MartinHjelmare/aiovlc/pull/432),
  [`bc266e6`](https://github.com/MartinHjelmare/aiovlc/commit/bc266e6d26e2fd176584f05141c8e5668b46a44b))


## v0.17.1 (2026-12-26)

### Bug Fixes

- Refuse text parameters that are not valid UTF-8
  ([#433](https://github.com/MartinHjelmare/aiovlc/pull/433),
  [`d97a8f0`](https://github.com/MartinHjelmare/aiovlc/commit/d97a8f0c89e40d537549a70180176010b684c90d))


## v0.17.0 (2026-12-26)

### Bug Fixes

- Raise connection error when VLC shuts down during login
  ([#431](https://github.com/MartinHjelmare/aiovlc/pull/431),
  [`5cfb707`](https://github.com/MartinHjelmare/aiovlc/commit/5cfb707f78159227ab5a3485bdb49a1f7547b82a))

### Breaking Changes

- Client.login() raises ConnectError("VLC is shutting down") when VLC replies "Shutting down." to
  the password, instead of CommandError("Unexpected password response: Shutting down."). The
  connection is closed as before.


## v0.16.0 (2026-12-26)

### Features

- Add track and video setting commands ([#427](https://github.com/MartinHjelmare/aiovlc/pull/427),
  [`a068b2d`](https://github.com/MartinHjelmare/aiovlc/commit/a068b2d579b8c5ef0066233da4ea1fb7790e71cb))


## v0.15.0 (2026-12-26)

### Features

- Add logout and shutdown commands ([#426](https://github.com/MartinHjelmare/aiovlc/pull/426),
  [`3bad053`](https://github.com/MartinHjelmare/aiovlc/commit/3bad053468d44322deda77e6a6b1947a0cc341b2))


## v0.14.0 (2026-12-26)

### Bug Fixes

- Refuse a negative position in seek ([#423](https://github.com/MartinHjelmare/aiovlc/pull/423),
  [`6908f49`](https://github.com/MartinHjelmare/aiovlc/commit/6908f4979ba5fc8a0b2ed77afd0ab8eba5c1c593))

### Features

- Add hotkey command ([#425](https://github.com/MartinHjelmare/aiovlc/pull/425),
  [`301d434`](https://github.com/MartinHjelmare/aiovlc/commit/301d4340eb8ebab7c43b4911a85d8aed1295e232))

### Breaking Changes

- `Client.seek` and `Seek` raise CommandParameterError for a negative number of seconds. Before, VLC
  read `seek -5` as a relative seek and moved back 5 seconds. Use `Client.seek_relative` to move
  back.


## v0.13.1 (2026-12-26)

### Bug Fixes

- Match the error line to the command that was sent for get_title
  ([#429](https://github.com/MartinHjelmare/aiovlc/pull/429),
  [`43d7e3e`](https://github.com/MartinHjelmare/aiovlc/commit/43d7e3efcae49a36bd799cbb561773eeb5f13578))

- Read a response to the prompt at the end of the received data
  ([#428](https://github.com/MartinHjelmare/aiovlc/pull/428),
  [`05ade60`](https://github.com/MartinHjelmare/aiovlc/commit/05ade60bc89deb38b166aaf8a2ffd2a96ed0275f))


## v0.13.0 (2026-12-26)

### Features

- Add title and chapter commands ([#422](https://github.com/MartinHjelmare/aiovlc/pull/422),
  [`9dacf03`](https://github.com/MartinHjelmare/aiovlc/commit/9dacf03a5acaf1f66249485aa4fe73be45913a08))


## v0.12.0 (2026-12-26)

### Features

- Add playback rate and frame commands ([#421](https://github.com/MartinHjelmare/aiovlc/pull/421),
  [`54f3340`](https://github.com/MartinHjelmare/aiovlc/commit/54f334034699d59e33fe5ba6a9085fd7cf32885d))


## v0.11.0 (2026-12-26)

### Features

- Add is_playing, get_title and stats commands
  ([#418](https://github.com/MartinHjelmare/aiovlc/pull/418),
  [`787735a`](https://github.com/MartinHjelmare/aiovlc/commit/787735a1bd690587202824f6f0c6c8638b302244))

- Add relative seek, relative volume, volume steps and item options
  ([#419](https://github.com/MartinHjelmare/aiovlc/pull/419),
  [`b145f23`](https://github.com/MartinHjelmare/aiovlc/commit/b145f23cda83560df1cb4f73c79353646c6482c7))


## v0.10.0 (2026-12-26)

### Bug Fixes

- Do not send a waiting command on a new connection
  ([#415](https://github.com/MartinHjelmare/aiovlc/pull/415),
  [`5e7386d`](https://github.com/MartinHjelmare/aiovlc/commit/5e7386dd0896fff3b64d7e8c2842380f47298ab2))

- Include the VLC text in the unknown command error
  ([#411](https://github.com/MartinHjelmare/aiovlc/pull/411),
  [`c834fca`](https://github.com/MartinHjelmare/aiovlc/commit/c834fca01f21ba6683debe4388a635a4a2bf5db2))

- Type the client timeout as float ([#412](https://github.com/MartinHjelmare/aiovlc/pull/412),
  [`b1ac4c3`](https://github.com/MartinHjelmare/aiovlc/commit/b1ac4c3c54d8620bf6108323b0e6aecefa6f05dc))

### Features

- Add sort command ([#417](https://github.com/MartinHjelmare/aiovlc/pull/417),
  [`14326f6`](https://github.com/MartinHjelmare/aiovlc/commit/14326f6dfc9a1ab184d7504f70c63568267e5987))

- Export the client and the exceptions from the package
  ([#413](https://github.com/MartinHjelmare/aiovlc/pull/413),
  [`bfeee31`](https://github.com/MartinHjelmare/aiovlc/commit/bfeee31164656781b8d57caa8ecc86439aadba4d))

- Keep info values as strings ([#414](https://github.com/MartinHjelmare/aiovlc/pull/414),
  [`883ca5b`](https://github.com/MartinHjelmare/aiovlc/commit/883ca5bf46531b1cb19775bd7e5d0e16047b7df9))


## v0.9.5 (2026-12-26)

### Bug Fixes

- Close connection after failed login ([#409](https://github.com/MartinHjelmare/aiovlc/pull/409),
  [`ed42854`](https://github.com/MartinHjelmare/aiovlc/commit/ed42854600632918f3a3e6426d8bfb6baf4ab48f))


## v0.9.4 (2026-12-26)

### Bug Fixes

- Decode with replacement and strip telnet commands
  ([#408](https://github.com/MartinHjelmare/aiovlc/pull/408),
  [`15cb42d`](https://github.com/MartinHjelmare/aiovlc/commit/15cb42d521a7bc984e7bbd265ab2695118dab95e))


## v0.9.3 (2026-12-26)

### Bug Fixes

- Close connection after failed command ([#407](https://github.com/MartinHjelmare/aiovlc/pull/407),
  [`fd9241d`](https://github.com/MartinHjelmare/aiovlc/commit/fd9241d76419f370ba9578c73507e04ea05b6478))


## v0.9.2 (2026-12-26)

### Bug Fixes

- Refuse a seek parameter that is not an integer
  ([#406](https://github.com/MartinHjelmare/aiovlc/pull/406),
  [`9a5bedd`](https://github.com/MartinHjelmare/aiovlc/commit/9a5bedd80940e70478894a1afb85ff77c2b1e4ff))


## v0.9.1 (2026-12-26)

### Bug Fixes

- Frame responses on prompt at line start
  ([#404](https://github.com/MartinHjelmare/aiovlc/pull/404),
  [`b0bc343`](https://github.com/MartinHjelmare/aiovlc/commit/b0bc343bb35823c93e5db2a329c8104744f15716))


## v0.9.0 (2026-12-26)

### Bug Fixes

- Add debug option and client subcommand to CLI
  ([#400](https://github.com/MartinHjelmare/aiovlc/pull/400),
  [`157ba2c`](https://github.com/MartinHjelmare/aiovlc/commit/157ba2c663a080bb902689d11c84a6991814f3ba))

### Documentation

- Import asyncio in the usage example and add usage to the README
  ([#402](https://github.com/MartinHjelmare/aiovlc/pull/402),
  [`05164de`](https://github.com/MartinHjelmare/aiovlc/commit/05164deb2b3badd975b672635ed18d9809214072))

### Breaking Changes

- The CLI client is now a subcommand. Use `aiovlc client --password ...` instead of `aiovlc
  --password ...`. The library API does not change.


## v0.8.3 (2026-12-25)

### Bug Fixes

- Raise parse error for unexpected command output
  ([#399](https://github.com/MartinHjelmare/aiovlc/pull/399),
  [`4c03d94`](https://github.com/MartinHjelmare/aiovlc/commit/4c03d9467338c8477d48c6c8be0c9d9fdb357189))


## v0.8.2 (2026-12-25)

### Bug Fixes

- Refuse line breaks in command parameters
  ([#398](https://github.com/MartinHjelmare/aiovlc/pull/398),
  [`aea2575`](https://github.com/MartinHjelmare/aiovlc/commit/aea25756708f18e824dfe851656ea8bfb62631d6))


## v0.8.1 (2026-12-25)

### Bug Fixes

- Permit volume 500 ([#396](https://github.com/MartinHjelmare/aiovlc/pull/396),
  [`3382735`](https://github.com/MartinHjelmare/aiovlc/commit/3382735b54531414987f9533fb25f3919ab97623))


## v0.8.0 (2026-10-21)

### Features

- Add loop and repeat commands ([#327](https://github.com/MartinHjelmare/aiovlc/pull/327),
  [`01cfb34`](https://github.com/MartinHjelmare/aiovlc/commit/01cfb34741df6cd6bc2608cf2cc5854bfcab5f9e))


## v0.7.0 (2026-03-06)

### Build System

- Run copier update ([#289](https://github.com/MartinHjelmare/aiovlc/pull/289),
  [`d9085a2`](https://github.com/MartinHjelmare/aiovlc/commit/d9085a2db20b9b8882d27fea94b6dd669210a3b1))

### Chores

- Require Python 3.13 ([#340](https://github.com/MartinHjelmare/aiovlc/pull/340),
  [`165a094`](https://github.com/MartinHjelmare/aiovlc/commit/165a094d650ae9c2328c50bf88a19635c8a640c7))

### Breaking Changes

- Drop support for Python 3.11 and 3.12


## v0.6.6 (2025-02-27)

### Bug Fixes

- **deps**: Update dependency typer to v0.15.2
  ([`2cd73b4`](https://github.com/MartinHjelmare/aiovlc/commit/2cd73b4f677dfc859e7f33c27b2b4a23b29eb777))


## v0.6.5 (2024-12-04)

### Bug Fixes

- **deps**: Update dependency typer to v0.15.1
  ([`51bc14e`](https://github.com/MartinHjelmare/aiovlc/commit/51bc14e0dd46993e5f24c8b0cd7d17929c618aed))


## v0.6.4 (2024-12-03)

### Bug Fixes

- **deps**: Update dependency typer to ^0.15.0
  ([`ffbae6b`](https://github.com/MartinHjelmare/aiovlc/commit/ffbae6b648ec02d298fad0a201317f2c540895a0))


## v0.6.3 (2024-11-29)

### Bug Fixes

- **deps**: Update dependency typer to ^0.14.0
  ([`5dedcd8`](https://github.com/MartinHjelmare/aiovlc/commit/5dedcd890ad829e3aee11e405365e55205a614d7))


## v0.6.2 (2024-11-19)

### Bug Fixes

- **deps**: Update dependency typer to v0.13.1
  ([`ab669d6`](https://github.com/MartinHjelmare/aiovlc/commit/ab669d67de4686b8357cd2bc8b8dc44bae077453))


## v0.6.1 (2024-11-08)

### Bug Fixes

- **deps**: Update dependency typer to ^0.13.0
  ([`9f80c6a`](https://github.com/MartinHjelmare/aiovlc/commit/9f80c6a4a4126c1bd8a118bd58a6442eb6884f2c))


## v0.6.0 (2024-09-24)

### Features

- Make cli optional ([#270](https://github.com/MartinHjelmare/aiovlc/pull/270),
  [`f05b428`](https://github.com/MartinHjelmare/aiovlc/commit/f05b428227a0dbcb6c85e231d207dd16bab0f004))


## v0.5.1 (2024-09-21)

### Bug Fixes

- License notation ([#268](https://github.com/MartinHjelmare/aiovlc/pull/268),
  [`3b80d96`](https://github.com/MartinHjelmare/aiovlc/commit/3b80d96598a489d335210bd4deff327c42a17d44))


## v0.5.0 (2024-09-20)

### Features

- Add connection and command timeout ([#267](https://github.com/MartinHjelmare/aiovlc/pull/267),
  [`3ea3fbb`](https://github.com/MartinHjelmare/aiovlc/commit/3ea3fbbec305eb52a20d58bc15fd2be7a10f9b09))


## v0.4.4 (2024-09-10)

### Bug Fixes

- **deps**: Update dependency rich to v13.8.1
  ([`d1bb220`](https://github.com/MartinHjelmare/aiovlc/commit/d1bb220400c7253568992ee982aa8a745a9bf417))


## v0.4.3 (2024-08-26)

### Bug Fixes

- **deps**: Update dependency rich to v13.8.0
  ([`e72e6d3`](https://github.com/MartinHjelmare/aiovlc/commit/e72e6d33412b975b3072c7857224754ec84eedc6))


## v0.4.2 (2024-08-25)

### Bug Fixes

- **deps**: Update dependency typer to v0.12.5
  ([`418eb16`](https://github.com/MartinHjelmare/aiovlc/commit/418eb16b6b322646125bc66361a0681ba4646169))


## v0.4.1 (2024-08-17)

### Bug Fixes

- **deps**: Update dependency typer to v0.12.4
  ([`57bb799`](https://github.com/MartinHjelmare/aiovlc/commit/57bb79953055f667ce4fa9e80cf6ae5cda534d75))


## v0.4.0 (2024-08-10)

### Chores

- Require python 3.11 ([#263](https://github.com/MartinHjelmare/aiovlc/pull/263),
  [`c69256b`](https://github.com/MartinHjelmare/aiovlc/commit/c69256b6b0d0b48af7d9249204b7e0d4ad3719c8))

### Breaking Changes

- Drop support for python 3.9 and 3.10


## v0.3.3 (2024-08-10)

### Bug Fixes

- **deps**: Update dependency typer to ^0.12.0
  ([`ee95fd7`](https://github.com/MartinHjelmare/aiovlc/commit/ee95fd7601a8e97d8938642d940cc87efaf2eff9))


## v0.3.2 (2023-10-15)

### Bug Fixes

- Add back pypi token ([#241](https://github.com/MartinHjelmare/aiovlc/pull/241),
  [`ca9fb9e`](https://github.com/MartinHjelmare/aiovlc/commit/ca9fb9e1874f533e187b2788969a40ec10da3d3e))


## v0.3.1 (2023-10-15)

### Bug Fixes

- Correctly parse volume with decimal seperator
  ([#238](https://github.com/MartinHjelmare/aiovlc/pull/238),
  [`35acae2`](https://github.com/MartinHjelmare/aiovlc/commit/35acae2ee99c4aa2bb5472cb33a94d1f994d3f47))

### Documentation

- Fix index readme path ([#222](https://github.com/MartinHjelmare/aiovlc/pull/222),
  [`36f7125`](https://github.com/MartinHjelmare/aiovlc/commit/36f7125a7ba1676128712810233acdf42ce5eb86))


## v0.3.0 (2023-01-14)

### Chores

- Drop support for python 3.8 ([#214](https://github.com/MartinHjelmare/aiovlc/pull/214),
  [`9516128`](https://github.com/MartinHjelmare/aiovlc/commit/951612846ccc27a9a47552586ae10fde1f209347))

### Documentation

- Extend docs ([#212](https://github.com/MartinHjelmare/aiovlc/pull/212),
  [`90e8499`](https://github.com/MartinHjelmare/aiovlc/commit/90e84997fff26047ab2aaafad5ea6a241f9745c3))

### Breaking Changes

- Drop support for python 3.8


## v0.2.1 (2023-01-14)


## v0.2.0 (2023-01-14)


## v0.1.0 (2021-10-12)

- Initial Release
