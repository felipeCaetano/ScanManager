# Scanner Manager

**Aplicação desktop em Python para detectar scanners, digitalizar documentos e gerar PDFs multipágina no Windows.**

> **Estado:** v1.0 funcional, validada com **HP Color LaserJet Pro MFP 4303** em captura duplex contínua pelo alimentador automático (ADF), visualização das imagens e exportação para PDF multipágina. A versão 1.1 está planejada.

## ✨ Funcionalidades

### Disponíveis na v1.0

- Detecção de scanners via **WIA** e descoberta de serviços **eSCL** na rede.
- Interface gráfica desenvolvida com **PySide6**.
- Digitalização pelo **ADF** com captura de todas as folhas alimentadas, sem informar previamente a quantidade.
- Digitalização **duplex** (frente e verso) com **WIA 2.0 nativo / `IWiaTransfer`** no equipamento HP testado.
- Recebimento de páginas em **JPEG**.
- Pré-visualização, exclusão e reordenação das páginas digitalizadas.
- Exportação de todas as páginas para **um único PDF multipágina**.
- Tratamento de bloqueio temporário de arquivos JPEG pelo driver WIA.

> **Compatibilidade:** o fluxo nativo de ADF duplex foi comprovado na HP Color LaserJet Pro MFP 4303. A descoberta de outros dispositivos não garante que todas as funções estejam disponíveis neles.

## 🖥️ Requisitos

- **Windows** com o scanner instalado e acessível pelo driver WIA.
- **Python 3** e `pip`.
- Scanner compatível; para o fluxo duplex contínuo validado, **HP Color LaserJet Pro MFP 4303**.
- Dependências: `PySide6`, `Pillow`, `comtypes`, `pywin32`, `zeroconf` e `requests`.

**Não é necessário compilador C++.** A comunicação WIA nativa é realizada em Python por interfaces COM.

## 🚀 Instalação

1. Clone ou baixe os arquivos deste projeto e mantenha os módulos Python na mesma pasta.
2. Instale as dependências no terminal do Windows:

   ```powershell
   py -m pip install --user PySide6 Pillow comtypes pywin32 zeroconf requests
   ```

3. Execute:

   ```powershell
   py scanner_manager_integrado.py
   ```

> Em ambientes corporativos, a instalação das bibliotecas e o acesso ao scanner dependem das políticas locais. A opção `--user` instala pacotes no perfil do usuário, quando permitido.

## 📄 Como digitalizar e gerar um PDF

1. Abra o **Scanner Manager** e clique em **Detectar scanners**.
2. Selecione o dispositivo WIA **HP Color LaserJet Pro MFP 4303**.
3. Escolha a origem **Alimentador**.
4. Marque **Frente e verso (ADF nativo HP)**.
5. Coloque as folhas no ADF e inicie a digitalização.
6. Aguarde o alimentador esvaziar e confira as páginas na interface.
7. Exclua ou reorganize páginas, se necessário.
8. Clique em **Salvar PDF multipágina** e escolha o destino.

**Exemplo validado:** duas folhas frente e verso geraram quatro imagens JPEG, que foram visualizadas e exportadas para um PDF multipágina aberto com sucesso.

## 🧩 Estrutura atual

```text
scanner-manager/
├── scanner_manager_integrado.py       # Interface gráfica e orquestração
├── wia_adf_duplex_todas.py            # Captura WIA nativa contínua pelo ADF
├── wia_adf_duplex_jpeg.py             # Configuração de propriedades WIA/JPEG
├── teste_queryinterface_digitalizar.py # Interfaces COM e funções auxiliares
└── README.md
```

A organização acima corresponde ao pacote integrado atual. A separação em módulos `core/`, `backends/`, `processing/` e `ui/` é uma melhoria planejada para a v1.1.

## ⚙️ Detalhes técnicos

No caminho nativo validado, a configuração é aplicada ao item **Feeder** da árvore WIA 2.0:

| Propriedade | ID | Configuração utilizada |
| --- | ---: | --- |
| Seleção de origem/duplex | `3088` | `4` (duplex) |
| Quantidade de páginas | `3096` | `0` (captura contínua até esvaziar o ADF) |
| Formato de transferência | `4106` | GUID de JPEG |

A aquisição utiliza **`IWiaTransfer::Download()`** e um callback que recebe um stream por imagem. O backend grava arquivos `.jpg` diretamente, usando compartilhamento de arquivo que permite sua leitura pela interface. As propriedades alteradas são restauradas após a operação.

**Atenção:** os valores acima foram testados no dispositivo e no caminho nativo descritos. Outros scanners e drivers podem expor propriedades ou comportamentos diferentes.

## ⚠️ Limitações conhecidas

- A escolha de **DPI** e **modo de cor** exibida na interface **ainda não é aplicada à captura WIA nativa da HP**; prevalecem os valores do driver.
- A captura nativa utiliza a identificação específica do dispositivo HP testado e o **segundo filho nativo** identificado operacionalmente como Feeder. Não se deve assumir essa mesma posição para outros modelos.
- O cancelamento da captura depende da resposta do driver WIA.
- Documentos muito extensos podem consumir bastante memória, pois as imagens são carregadas para a interface.
- A seleção automática de tamanho de papel e a alimentação de formatos misturados **ainda não foram implementadas nem validadas**.
- O comportamento de outras impressoras/scanners deve ser testado separadamente.

## 🗺️ Roadmap v1.1

- [ ] **Arquitetura e estabilidade:** modularização, logs, tratamento de erros COM e limpeza de temporários.
- [ ] **DPI e cores:** resolução configurável e modos colorido, cinza e preto e branco, respeitando as capacidades do driver.
- [ ] **Formatos de papel:** seleção de A4, A5, Carta, Ofício/Legal e tamanhos personalizados quando suportados.
- [ ] **Detecção automática de tamanho:** investigar capacidades do driver e, quando viável, identificar o formato de cada página.
- [ ] **Lotes com formatos misturados:** avaliar limitações físicas do ADF e preservar dimensões distintas no PDF.
- [ ] **Páginas em branco:** sinalização e revisão antes de excluir.
- [ ] **Edição básica:** rotação, exclusão, reordenação e restauração.
- [ ] **Interface:** melhorar miniaturas, visualização, progresso e mensagens de erro.
- [ ] **PDF:** opções de qualidade e tamanho de arquivo.
- [ ] **Testes de regressão:** preservar a captura duplex contínua e a exportação multipágina da v1.0.

### Ideias para versões futuras

- OCR e **PDF pesquisável**.
- Correção automática de inclinação e detecção de bordas.
- Perfis de digitalização reutilizáveis.
- Compatibilidade validada com outros modelos de scanners.

## 🧪 Validação

A versão atual foi testada no Windows com a **HP Color LaserJet Pro MFP 4303**, incluindo:

- Captura duplex de múltiplas folhas pelo ADF.
- Geração e abertura dos JPEGs de cada face.
- Exibição das imagens na interface.
- Geração e abertura de um PDF multipágina.

Esses resultados se referem ao ambiente de teste e não representam uma certificação de compatibilidade universal.

## 🤝 Contribuições

Sugestões, relatórios de erros e melhorias são bem-vindos. Ao relatar um problema, informe:

1. Modelo do scanner e tipo de conexão (USB, rede/WIA/eSCL).
2. Versão do Windows e do Python.
3. Operação executada (mesa, ADF, simplex ou duplex).
4. Mensagem de erro ou traceback, **sem incluir dados pessoais ou documentos digitalizados**.

## 📜 Licença

**Ainda não definida.** Antes de disponibilizar o projeto para reutilização por terceiros, adicione um arquivo `LICENSE` com a licença escolhida.

---

*Scanner Manager: digitalização de documentos em Python com foco em automação, controle e evolução incremental.*
