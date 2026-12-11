# Histórico de Versões (Changelog)

## [1.4.0] - 2026-12-11
### Adicionado
- Licenciamento oficial **Open Source (GNU GPL-3.0-or-later)** integrado ao pacote `.deb` e reconhecido pela Central de Programas (GNOME Software).
- Metadados completos **AppStream MetaInfo XML** (`io.github.redefacil.RedeFacil.metainfo.xml`) com classificação indicativa OARS Livre, links oficiais do projeto no GitHub, notas de versão e ícones PNG/SVG em múltiplas resoluções.
- Janela **Sobre o Rede Fácil** (`Adw.AboutWindow`) acessível pelo menu principal com informações da licença livre, créditos e links diretos para o código-fonte e suporte no GitHub.

## [1.3.0] - 2026-12-11
### Corrigido
- Corrigida a duplicação de pastas conectadas na barra lateral do Gerenciador de Arquivos (Nautilus/Arquivos), com limpeza automática de marcadores redundantes.

## [1.2.0] - 2026-12-11
### Adicionado
- Seleção e mapeamento de **múltiplas pastas simultaneamente** com caixas de seleção e botão *Marcar Todas*.
- **Desinstalador 100% gráfico** integrado ao aplicativo (via Polkit/`pkexec`), sem necessidade de linha de comando.

## [1.1.0] - 2026-12-11
### Adicionado
- Novo motor direto via `libsmbclient` para listar pastas compartilhadas em servidores Windows, Samba e storages NAS (SMB1 a SMB3), com navegação em subpastas e autenticação gráfica automática.

## [1.0.0] - 2026-12-10
### Adicionado
- Versão inicial em GTK4 + Libadwaita com scanner automático de rede local, suporte a SMB, SFTP/SSH, WebDAV/Nextcloud, FTP/FTPS e NFS, armazenamento seguro no GNOME Keyring e reconexão automática no login.
