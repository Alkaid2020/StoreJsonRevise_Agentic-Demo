# Shop Config Editor — 设计文档

> AI 驱动的商铺 JSON 配置自动化修改工具，核心是演示 **Harness Engineering** 模式：
> 如何把大模型能力二次封装成一个可靠、可控、可复用的工程工具。

---

## 1. 背景与问题定义

### 核心问题

电商平台的商铺配置通常以大型 JSON 文件管理（数百个商品、分类、SEO 字段、库存、变体……），
当需要批量修改时面临两种困境：

| 传统做法 | 痛点 |
|---|---|
| 手写脚本处理 | 需要精确理解 schema，改需求就改代码，维护成本高 |
| 人工逐条编辑 | 时间成本极高，容易出错，无法规模化 |

**这个工具的答案**：用 AI 理解意图 + 工程化的工具链执行，两者各司其职。

---

## 2. 技术选型

### 2.1 AI 模型：Google Gemini 2.5 Flash

| 候选 | 理由 |
|---|---|
| **Gemini 2.0 Flash** ✓ | 免费层 API 额度充足，适合 demo；Function Calling 成熟；上下文窗口 1M tokens |
| Claude Opus/Sonnet | 能力更强（Extended Thinking），但需付费 API Key，门槛高 |
| GPT-4o | 同等能力，OpenAI 账号依赖；Function Calling 格式略有差异 |
| 本地模型 (Ollama) | 零成本，但 Function Calling 准确率不稳定，不适合生产级工具 |

**选择原因**：demo 阶段优先降低使用门槛，Gemini API Key 可免费获取（Google AI Studio）。
架构上完全可以替换为任意支持 Function Calling 的模型，因为 AI 层被 `ai_editor.py` 完全隔离。

### 2.2 语言与依赖

```
Python 3.11+        — 标准库足够，类型注解清晰
google-genai        — 官方 Gemini SDK，支持 Chat + Function Calling
rich                — 终端彩色输出，让 tool call 流程可视化
faker               — 生成真实感强的 mock 商品数据
python-dotenv       — 本地管理 API Key，不入 git
```

**为什么不用 LangChain/LlamaIndex？**
引入框架会隐藏 agentic loop 的控制流，而这个 demo 的核心目标就是让 Harness Engineering 模式
对读者"显形"。手写循环比框架更教育性，代码量也更少。

---

## 3. 方案设计

### 3.1 整体架构

```
┌─────────────────────────────────────────────────────┐
│                     main.py (CLI)                   │
│  generate | rule | ai | validate                    │
└──────────┬───────────┬──────────────────────────────┘
           │           │
    ┌──────▼──────┐  ┌─▼──────────────────────────────┐
    │ rule_editor │  │          ai_editor              │
    │  (no AI)    │  │   Gemini Function Calling loop  │
    └──────┬──────┘  └──────────────┬─────────────────┘
           │                        │
           │              ┌─────────▼──────────┐
           │              │       tools.py      │
           │              │  7 tool functions   │
           └──────────────►  + _deep_merge      │
                          └─────────┬───────────┘
                                    │
                          ┌─────────▼───────────┐
                          │      index.py        │
                          │  ShopIndex (compact) │
                          └─────────┬────────────┘
                                    │
                          ┌─────────▼───────────┐
                          │     data/shop.json   │
                          │   (21k 行, ~575KB)   │
                          └─────────────────────┘
```

### 3.2 两种修改模式

#### Mode 1 — 规则引擎（无 AI）

```
load JSON → mutate in-memory → write once → validate
```

适合：有明确规则逻辑，确定性强的场景（价格调整、批量打标签、状态变更）。
优点：零 API 成本，毫秒级执行，完全可测试。

#### Mode 2 — AI 语义编辑

```
build_index → embed in system_prompt
     ↓
Gemini ← instruction + compact index (~6KB)
     ↓ function_call: get_schema_index
     ↓ function_call: read_products(filter=...)
     ↓ function_call: batch_patch_products(ids=[...], patch={...})
     ↓ function_call: validate_file
     ↓ text: "已将 14 个户外商品价格打折..."
```

适合：模糊意图、跨字段逻辑、自然语言描述的批量操作。

### 3.3 核心数据结构：ShopIndex

```python
@dataclass
class ProductSummary:
    id, sku, name, category_id, status
    price_base, price_sale, tags, promo_tag
    inventory_qty, brand

@dataclass
class ShopIndex:
    shop_meta      # dict，顶层元数据
    categories     # dict[id → full_obj]，小，完整存储
    products       # list[ProductSummary]，紧凑摘要
```

**原始文件 575KB → 索引 ~6KB**（压缩比 ~100:1），可直接嵌入 system prompt。

---

## 4. 关键 Tradeoff 分析

### 4.1 索引策略：紧凑摘要 vs. 完整加载

| 方案 | 优点 | 缺点 |
|---|---|---|
| **紧凑索引 + 按需加载** ✓ | 不受文件大小限制；context 可控；速度快 | 多一次文件读取（read_products）|
| 全量加载到 context | 实现简单 | 575KB 原始 JSON > 大多数模型实际可用 context；token 费用高 |
| 向量检索 | 支持语义搜索 | 引入 embedding 依赖，过度设计 |

**结论**：对于"万行配置"这个量级，紧凑索引是必要的，不是优化。
Gemini 1M context 理论上能放下，但 API 费用和延迟都不划算。

### 4.2 写入策略：Merge Patch vs. 整文件重写

| 方案 | 优点 | 缺点 |
|---|---|---|
| **RFC 7396 Merge Patch** ✓ | 只改需要改的字段；审计友好；不丢失 AI 未看到的字段 | 实现稍复杂（`_deep_merge`）|
| 让 AI 输出完整 JSON | 简单 | AI 输出 250 个商品的完整 JSON 不现实；幻觉风险高 |
| 整文件 load → mutate → write | 规则模式下合理 | AI 模式下 AI 没看到全量数据，无法输出全量 |

**`_deep_merge` 语义**：
- 有值 → 覆盖
- `null` → 删除该 key
- 嵌套 dict → 递归 merge（不整体替换）

### 4.3 Agentic Loop：手写 vs. 框架

| 方案 | 优点 | 缺点 |
|---|---|---|
| **手写 chat loop** ✓ | 完全透明；每一步可 log；无黑盒 | 需要自己处理多轮消息格式 |
| LangChain Agent | 减少样板代码 | 隐藏控制流；版本碎片化；调试难 |
| Function calling 框架 | 自动 dispatch | 失去对 dry-run、verbose 的细粒度控制 |

**选择原因**：Harness Engineering 的核心价值就在于"可见性"（observability）。
手写 loop 让每一次 function call 都可以被拦截（dry-run）、打印（verbose）、记录（--log）。

### 4.4 验证时机

AI 模式下，system prompt 强制要求 Gemini 在所有编辑完成后调用 `validate_file`。
这是一个 **post-tool hook** 模式：不是在代码层硬验证，而是通过 prompt 工程让模型
主动负责完整性检查。

优点：灵活（模型可以决定什么时候验证）。
缺点：依赖 prompt 遵从，模型有可能跳过。
**缓解**：在 `run_ai_edit` 返回前如果 tool_call_log 中没有 `validate_file`，
可以在调用方补一次（当前 demo 未实现，生产环境应加）。

### 4.5 模型可替换性

AI 层的接口面只有：
1. `GEMINI_API_KEY` 环境变量
2. `run_ai_edit(file_path, instruction, model, ...)` 函数签名
3. `_build_gemini_tools()` 中的 schema 定义

切换到 Claude、GPT-4o 或其他模型，只需重写 `ai_editor.py`，
`tools.py`、`index.py`、`rule_editor.py` 全部不需要改动。

---

## 5. 项目结构

```
SaaS MCP/
├── main.py                  CLI 入口（argparse），串联所有模式
├── requirements.txt         4 个依赖
├── .env.example             API Key 模板
├── data/
│   └── shop.json            生成的 21,358 行 mock 数据（575KB）
└── shop_editor/
    ├── generate.py          Mock 数据生成器（250 商品 × 12 分类）
    ├── index.py             ShopIndex：紧凑内存索引 + context 序列化
    ├── tools.py             7 个工具函数 + _deep_merge + I/O helpers
    ├── rule_editor.py       7 条规则的确定性引擎（无 AI 依赖）
    └── ai_editor.py         Gemini Function Calling agentic loop
```

---

## 6. 快速上手

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 配置 API Key（免费：https://aistudio.google.com/apikey）
cp .env.example .env
# 编辑 .env，填入 GEMINI_API_KEY=AIza...

# 3. 生成 mock 数据
python main.py generate

# 4. 规则模式（不需要 API Key）
python main.py rule --rule increase_prices --percent 10
python main.py rule --rule add_promo_tag --max-price 50 --tag SUMMER_SALE
python main.py rule --rule deactivate_out_of_stock

# 5. AI 模式（需要 API Key）
python main.py ai --instruction "把所有户外类商品的促销标签改为 OUTDOOR_FEST" --verbose
python main.py ai --instruction "Add a 'clearance' promo tag to all products with inventory under 10" --dry-run
python main.py ai --instruction "将所有耳机商品的 SEO 标题更新，加上'免费配送'字样" --verbose

# 6. 验证文件完整性
python main.py validate
```


