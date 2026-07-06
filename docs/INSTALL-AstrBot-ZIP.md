# AstrBot 插件 zip 安装排查（仅 WebUI 上传时用）

## 这个报错是什么意思？

```
BadRequestKeyError: 'file'
```

**含义：WebUI 发出的请求里根本没有带上 zip 文件。**  
AstrBot 还没开始解压，和 GitHub、zip 里文件夹叫什么 **无关**。

---

## 和 GitHub 有关系吗？

**没有。**  
「上传插件 zip」是浏览器 → 你的 AstrBot 服务器，不经过 GitHub。  
单位电脑不能上 GitHub，只影响**插件市场在线安装**，不影响本地 zip 上传。

---

## 请按这个顺序试

### ① 确认走的是「上传文件」

1. WebUI 左侧 **插件**
2. 右下角 **+**
3. 选 **上传 / 本地文件**（不是填 GitHub 链接的那个）
4. 点 **选择文件**，选中 `.zip` 后，应能看到文件名
5. 再点 **安装 / 确定**

没出现文件名就点确定 → 很容易触发 `'file'` 报错。

### ② zip 必须包含 `mcc/` 整个文件夹（本次报错原因）

日志里 `No module named 'mcc'` = **zip 里只有 main.py，没有带上 mcc 文件夹**。

用资源管理器打开 zip，必须能看到：

```
menstrual_cycle_companion/
├── main.py
├── metadata.yaml
├── _conf_schema.json
├── requirements.txt
└── mcc/              ← 整个文件夹都要有！
    ├── middleware.py
    ├── services/
    └── ...
```

**不要**只压缩 main.py 和几个配置文件；**要压缩整个插件文件夹**（含 mcc）。

### ③ zip 怎么打

1. 文件夹名：`menstrual_cycle_companion`
2. **zip 文件名也用**：`menstrual_cycle_companion.zip`
3. zip 里第一层就是这个文件夹（不要只压里面的 `main.py`）

```
menstrual_cycle_companion.zip
└── menstrual_cycle_companion/
    ├── main.py
    ├── metadata.yaml
    ├── _conf_schema.json
    ├── requirements.txt
    └── mcc/
```

**Windows 推荐**：在文件夹**外面**右键文件夹 →「压缩为 ZIP」，不要全选文件再压。

也可在项目里运行：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\pack-plugin.ps1
```

会在 `dist/` 生成 `menstrual_cycle_companion.zip`。

**重要（AstrBot 4.20.1 解压机制）**：服务端只会把 zip **第一条路径**当作插件根目录再展开。  
Windows 自带「压缩文件夹」/ `Compress-Archive` 可能把 `pages/` 排在最前，导致 **`mcc/` 根本没被覆盖**，出现 `config_sync` 缺失。  
请务必用上面的 `pack-plugin.ps1`（或 `scripts/pack-plugin.py`）打包。

### ④ 安装前请先删旧插件（推荐）

若之前安装失败过，WebUI 里**删除** `plugin_upload_menstrual-cycle-companion` 后再传新 zip，避免残留旧 `mcc/`。

### ⑤ 单位电脑常见拦路虎

| 可能原因 | 怎么办 |
|----------|--------|
| 公司代理 / 杀软 | 换手机热点试一次；或换 Firefox |
| 浏览器插件 | 无痕模式再试 |
| 文件太大 / 特殊路径 | zip 放到桌面，文件名纯英文 |
| WebUI 缓存 | Ctrl+F5 强刷后再传 |

### ④ 仍不行：用 curl 直传（能访问 AstrBot 地址即可）

在**能访问 AstrBot 的电脑**上（不用 GitHub）：

```bash
curl -X POST "http://你的AstrBot地址:6185/api/plugin/install-upload" \
  -H "Authorization: Bearer 你的WebUI登录token" \
  -F "file=@menstrual_cycle_companion.zip"
```

Token 获取：浏览器 F12 → 网络 → 任意已登录 API 请求 → 请求头里的 `Authorization: Bearer ...`

成功会返回 JSON「安装成功」。

---

## 装好后

1. 插件列表里找 **生理期的暖心小贴士**
2. 启用插件
3. 发 `/周期概览` 测试

若变成**别的错误**（版本不兼容、缺依赖等），把**完整新日志**贴出来即可——那就说明 zip 已经传上去了。
