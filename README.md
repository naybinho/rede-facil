<div align="center">

<img src="assets/io.github.redefacil.RedeFacil.svg" alt="Ícone do Rede Fácil" width="112" height="112" />

# Rede Fácil

**Mapeador gráfico de pastas de rede para Linux — 100% sem linha de comando**

[![Licença: GPL v3+](https://img.shields.io/badge/Licen%C3%A7a-GPLv3%2B-blue.svg)](LICENSE)
[![Interface: GTK4 + Libadwaita](https://img.shields.io/badge/UI-GTK4%20%2B%20Libadwaita-3584e4.svg)](https://gnome.pages.gitlab.gnome.org/libadwaita/)
[![Plataforma: Linux](https://img.shields.io/badge/Plataforma-Ubuntu%20%7C%20Debian%20%7C%20Zorin%20OS%20%7C%20Mint-26a269.svg)](https://github.com/naybinho/rede-facil/releases)

</div>

---

O **Rede Fácil** é um aplicativo **Open Source (GNU GPL-3.0+)** moderno e nativo para Linux (**GTK4 + Libadwaita**), projetado para quem deseja descobrir servidores na rede local e mapear pastas compartilhadas com a mesma simplicidade (ou ainda mais prático) que o *"Mapear Unidade de Rede"* do Windows — **sem digitar nenhum comando no terminal**.

---

## Principais Recursos

- **Scanner Automático da Rede Local**: encontra automaticamente computadores Windows, servidores Samba, storages NAS (Synology, QNAP, TrueNAS), máquinas Linux (SSH/SFTP), servidores FTP e NFS na sua sub-rede local, exibindo nome NetBIOS/DNS, grupo de trabalho e IP.
- **Listagem Visual de Pastas e Subpastas (`libsmbclient`)**: consulte todas as pastas compartilhadas de um servidor Windows/Samba/NAS (compatível de **SMB1 a SMB3**) com um clique, navegue dentro das subpastas e autentique-se em janela gráfica quando necessário.
- **Mapeamento em Lote (Múltiplas Pastas de Uma Só Vez)**: marque quantas pastas quiser na lista (ou clique em *Marcar Todas*) e mapeie todas simultaneamente.
- **Compatível com Caminhos do Windows e Nuvem**: cole diretamente endereços como `\\192.168.1.10\Financeiro`, links WebDAV do **Nextcloud / OwnCloud**, `sftp://...` ou `ip:/pasta` (NFS) para preenchimento automático.
- **Atalhos Locais Reais (`~/Pastas de Rede`)**: cria automaticamente links locais limpos para que qualquer aplicativo instalado (LibreOffice, VS Code, navegadores, editores) abra e salve arquivos na rede sem dificuldades, sem duplicar entradas na barra lateral do *Arquivos (Nautilus)*.
- **Segurança & Reconexão Automática**: guarda senhas criptografadas no **Chaveiro do Sistema (GNOME Keyring / `libsecret`)** e reconecta automaticamente suas pastas mapeadas ao iniciar a sessão do Linux.
- **Desinstalador Gráfico Integrado**: caso precise remover o programa no futuro, há uma opção 100% gráfica dentro do menu principal (`☰` → *Desinstalar Rede Fácil...*).

---

## Instalação Fácil (Sem Terminal!)

1. Acesse a página de [**Releases (Lançamentos)**](https://github.com/naybinho/rede-facil/releases/latest) aqui no GitHub e baixe o arquivo **`rede-facil_1.4.0_all.deb`**.
2. Abra sua pasta de Downloads e dê **dois cliques** no arquivo `.deb` baixado.
3. A **Central de Programas** do seu sistema (Ubuntu, Zorin OS, Debian, Linux Mint, Pop!_OS) abrirá — clique em **Instalar**.
4. Pronto! Abra o **Rede Fácil** diretamente pelo **Menu Iniciar** do seu sistema.

---

## Protocolos Suportados

| Protocolo | Uso Principal | Esquema Nativo |
| :--- | :--- | :--- |
| **SMB / CIFS** | Pastas compartilhadas do Windows, Samba e storages NAS | `smb://` |
| **SFTP / SSH** | Computadores e servidores Linux via SSH | `sftp://` |
| **WebDAVS (HTTPS)** | Nuvens privadas Nextcloud, OwnCloud e servidores WebDAV SSL | `davs://` |
| **WebDAV (HTTP)** | Servidores WebDAV na rede local | `dav://` |
| **FTP / FTPS** | Servidores de arquivos FTP tradicionais e com TLS | `ftp://` / `ftps://` |
| **NFS** | Exportações nativas de servidores Linux/Unix e NAS | `nfs://` |

---

## Estrutura do Projeto (Para Desenvolvedores e Contribuidores)

```text
rede-facil/
├── assets/
│   └── io.github.redefacil.RedeFacil.svg        # Ícone vetorial oficial
├── data/
│   ├── io.github.redefacil.RedeFacil.desktop    # Entrada XDG Desktop Menu
│   ├── io.github.redefacil.RedeFacil.metainfo.xml # Metadados AppStream (Central de Programas)
│   └── copyright                                # Licenciamento Debian DEP-5 (GPL-3.0+)
├── rede_facil/
│   ├── __init__.py                              # Metadados e versão do projeto
│   ├── browser.py                               # Navegador direto de pastas via libsmbclient e GIO
│   ├── models.py                                # Modelos e conversor de caminhos Windows/URI/NFS
│   ├── mounter.py                               # Montagem GIO/GVFS, atalhos locais e autostart
│   ├── scanner.py                               # Scanner multi-thread TCP + NetBIOS UDP 137
│   ├── storage.py                               # Persistência e integração com GNOME Keyring
│   ├── ui.py                                    # Interface gráfica GTK4 + Libadwaita
│   └── uninstaller.py                           # Desinstalador gráfico via Polkit (pkexec)
├── rede-facil                                   # Executável principal
├── build_deb.py                                 # Construtor do pacote instalável .deb
├── CHANGELOG.md                                 # Histórico de versões
└── LICENSE                                      # Licença GNU GPL v3.0
```

Para gerar um novo pacote `.deb` a partir do código-fonte em sistemas Debian/Ubuntu:

```bash
python3 build_deb.py
```

---

## Licença Open Source

Este projeto é **Software Livre e de Código Aberto**, distribuído sob os termos da licença [**GNU General Public License v3.0 ou posterior (GPL-3.0-or-later)**](LICENSE). Contribuições, sugestões e relatórios de problemas são muito bem-vindos em [Issues](https://github.com/naybinho/rede-facil/issues)!
