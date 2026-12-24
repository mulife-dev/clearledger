# ClearLedger（清账）Phase 1 — magicPlatform 模型定义应用

ClearLedger 是一套独立、确定性的服装零售与批发兼营核心进销存与账务内核。本仓库交付 **Phase 1 单一模型定义应用（`magic.model-package/v1`）** 权威源、11 个多文件生产 Go 功能块、确定性离线回归 Harness 与打包校验工具。

## 目录结构

- `design/`：范围决策、31 实体定义、状态机与动作、11 维库存公式、功能块、页面契约与授权矩阵。
- `definition/`：权威作者定义（`metadata.json`、31 实体 JSON、11 Go 块、`pages/definition.json`、`assets/`）。
- `package/`：确定性构建产物（`package.zip`、`unpacked/`、`SHA256SUMS`、`source-checks.json`）。
- `tools/`：`generate_model.py`（确定性生成器，纯 Python 3 标准库）、`validate_package.py`（独立静态契约校验器）。
- `harness/`：模拟 `magicBase` `ScriptActionEffect` 沙箱与乐观锁/幂等回执的确定性 Go 回归套件（18 组测试，直接编译运行 `definition/application/blocks/*/*.go` 未改动生产源码）。

## 规模概览（Phase 1）

- **31 实体 / 483 字段 / 31 项具名实体动作 / 1 项应用动作**
- **11 个多文件 Go 功能块**（全部通过 `go test -race` 离线验证，零 `delete` 变更、单批 `<= 15` 行、查询 `<= 16` 次、变更 `<= 64` 条）
- **29 个工作台页面 / 42 个冻结数据源 / 8 套 CAS 授权模板 / 4 项外观资源**

## 常用验证命令

```bash
python3 -B tools/generate_model.py
python3 -B tools/validate_package.py
go test -race -v ./harness/...
```

## 当前边界声明

- 严格使用已在 `magicPlatform` 参考应用核实的 `P-01`–`P-15` JSON 合同；`MP-02`–`MP-08` 升级位已在设计与 Go 块注释预留，待 `magicBase`/`magicRunner` 精确 DTO Schema 核实及 CI `:master` Live 验收后平滑启用。
- 本仓库离线校验与仿真测试通过不代表真实数据库与 Live `magicPlatform` 验收通过。
