import json
import re
import secrets
from pathlib import Path

from providers import find_cli_binary


SKILL_TEMPLATES = [
    {
        "id": "tpl-code-review",
        "name": "严谨代码审查清单",
        "description": "审查改动时优先排查边界条件、安全隐患、并发竞态与可维护性，并给出具体行号与修复建议。",
        "content": (
            "审查代码或方案时请按以下顺序输出：\n"
            "1. **高危/功能缺陷**：空值、越界、路径穿越、资源泄漏、并发竞争等。\n"
            "2. **性能与架构**：冗余 I/O、阻塞主线程、过度耦合。\n"
            "3. **可执行修复**：每条问题必须给出具体文件、定位和直接可用的改动建议，不讲空话。"
        ),
    },
    {
        "id": "tpl-office-report",
        "name": "高管一页纸汇报排版",
        "description": "输出报告时采用「核心结论前置 + 关键数据表 + 行动项清单」的清晰结构。",
        "content": (
            "整理总结或方案报告时请遵循：\n"
            "- 开头 3 句话内给出**核心结论与建议**；\n"
            "- 对比信息优先用 **Markdown 表格**；\n"
            "- 结尾附**下一步行动项（含优先级与验证标准）**，避免大段无层次文字。"
        ),
    },
    {
        "id": "tpl-excel-analysis",
        "name": "表格与数据核对规范",
        "description": "处理 CSV/Excel/财务数据时显式核对总计、口径差异、异常值与公式逻辑。",
        "content": (
            "分析表格或数据时请：\n"
            "1. 先列出字段口径、样本行数、缺失/异常值；\n"
            "2. 关键指标同时给出绝对值与环比/占比变化；\n"
            "3. 如发现汇总数与明细不一致，必须显式标出差异行与可能原因。"
        ),
    },
]

CODEX_PLUGIN_LABELS = {
    "documents": ("文档处理 (Documents)", "创建、读取与编辑 Word / 富文本文档"),
    "pdf": ("PDF 工具", "读取、提取、排版与校验 PDF 文档"),
    "spreadsheets": ("电子表格 (Spreadsheets)", "创建、分析与校验 Excel / 表格数据"),
    "presentations": ("演示文稿 (Presentations)", "生成与排版 PPT 幻灯片"),
    "template-creator": ("模板生成器", "创建可复用的文档与项目模板"),
    "codex-app-tools": ("Codex 应用工具", "内置桌面与文档协作工具集"),
    "browser": ("内置浏览器", "在会话中操作与检查网页"),
    "computer-use": ("桌面操作 (Computer Use)", "可视化查看并操作桌面界面"),
    "unified-computer-use": ("统一桌面操作", "跨窗口桌面自动化操作能力"),
    "visualize": ("数据可视化", "生成图表与交互式可视化结果"),
}

DSH_CURATED_PLUGINS = [
    ("dsh-tool-str-replace-editor", "文件读写与精准编辑", "提供文件查看、创建、精准字符串替换与行插入工具"),
    ("dsh-util-ripgrep", "Ripgrep 全文高速检索", "内置 ripgrep 引擎，毫秒级跨目录代码与文本搜索"),
    ("dsh-tool-terminal", "PowerShell / 持久终端", "支持持久化终端会话、命令执行与后台任务管理"),
    ("dsh-web-search-deepseek", "DeepSeek 官方联网搜索", "内置联网检索与网页内容抓取能力 (web_search / web_fetch)"),
    ("libreoffice-kit", "Office 办公文档套件", "基于 LibreOfficeKit 转换、重算与渲染 Word / Excel / PPT / PDF"),
    ("dsh-compaction", "智能上下文压缩", "长会话自动压缩历史与裁剪旧工具输出，延长有效上下文"),
    ("dsh-workspace-changes", "每轮工作区变更快照", "自动追踪每轮对话修改的文件清单与差异"),
    ("dsh-tool-subagent", "子代理与工作流编排", "支持拆分子任务派发子代理并行执行与汇总"),
    ("dsh-tool-schedule", "定时任务与巡检", "支持创建周期性或一次性定时触发任务"),
    ("dsh-tool-todo", "任务清单与目标推进", "结构化管理多步骤待办事项与目标完成度"),
]


def _parse_skill_md(path_obj):
    try:
        raw = path_obj.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "", "", ""
    name = path_obj.parent.name
    desc = ""
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            fm = parts[1]
            m_n = re.search(r'(?m)^name:\s*["\']?(.+?)["\']?\s*$', fm)
            m_d = re.search(r'(?m)^description:\s*["\']?(.+?)["\']?\s*$', fm)
            if m_n:
                name = m_n.group(1).strip()
            if m_d:
                desc = m_d.group(1).strip()
    if not desc:
        for ln in raw.splitlines():
            s = ln.strip().lstrip("#").strip()
            if s and not s.startswith("---"):
                desc = s[:140]
                break
    return name, desc, raw[:16000]


def _discover_codex():
    apps = []
    mcps = []
    skills = []
    home = Path.home()
    codex_dir = home / ".codex"
    if not codex_dir.is_dir():
        return apps, mcps, skills

    cfg_path = codex_dir / "config.toml"
    plugin_enabled = {}
    if cfg_path.is_file():
        try:
            lines = cfg_path.read_text(encoding="utf-8", errors="replace").splitlines()
            cur_section = None
            cur_kind = None
            for raw_ln in lines:
                ln = raw_ln.strip()
                if not ln or ln.startswith("#"):
                    continue
                if ln.startswith("[") and ln.endswith("]"):
                    sec = ln[1:-1].strip()
                    m_plug = re.match(r'^plugins\."?([^"@]+)(?:@([^"]+))?"?$', sec)
                    m_mcp = re.match(r'^mcp_servers\.([A-Za-z0-9_\-]+)$', sec)
                    if m_plug:
                        cur_kind = "plugin"
                        cur_section = (m_plug.group(1), m_plug.group(2) or "codex")
                        plugin_enabled.setdefault(cur_section, True)
                    elif m_mcp:
                        cur_kind = "mcp"
                        cur_section = m_mcp.group(1)
                        mcps.append({
                            "id": f"codex-mcp:{cur_section}",
                            "name": cur_section,
                            "description": "已在 Codex 本地配置启用的 MCP 服务器（通过 codex app-server 自动继承）",
                            "source": "codex",
                            "source_label": "Codex",
                            "enabled": True,
                            "editable": False,
                            "toggleable": False,
                            "path": str(cfg_path),
                            "badge": "官方 MCP",
                        })
                    else:
                        cur_kind = None
                        cur_section = None
                elif cur_kind == "plugin" and cur_section and re.match(r"^enabled\s*=\s*(true|false)", ln, re.I):
                    plugin_enabled[cur_section] = "true" in ln.lower()
                elif cur_kind == "mcp" and cur_section and re.match(r"^enabled\s*=\s*(true|false)", ln, re.I):
                    if mcps and mcps[-1]["name"] == cur_section:
                        mcps[-1]["enabled"] = "true" in ln.lower()
        except OSError:
            pass

    for (slug, market), enabled in sorted(plugin_enabled.items()):
        pretty, desc = CODEX_PLUGIN_LABELS.get(slug, (slug, f"Codex 插件（来源：{market}）"))
        apps.append({
            "id": f"codex-plugin:{slug}@{market}",
            "name": pretty,
            "description": desc,
            "source": "codex",
            "source_label": "Codex",
            "enabled": bool(enabled),
            "editable": False,
            "toggleable": False,
            "path": str(codex_dir / "plugins"),
            "badge": "Codex 插件",
        })

    # codex_apps built-in MCP hub
    mcps.append({
        "id": "codex-mcp:codex_apps",
        "name": "codex_apps",
        "description": "来自 Codex 插件的内置应用连接器（ChatGPT Space、Search Service、文档控制等）",
        "source": "codex",
        "source_label": "Codex",
        "enabled": True,
        "editable": False,
        "toggleable": False,
        "path": str(codex_dir / "plugins"),
        "badge": "来自插件",
    })

    skills_dir = codex_dir / "skills"
    if skills_dir.is_dir():
        for sk_file in sorted(skills_dir.rglob("SKILL.md")):
            name, desc, content = _parse_skill_md(sk_file)
            is_sys = ".system" in sk_file.parts
            skills.append({
                "id": f"codex-skill:{sk_file.parent.name}",
                "name": name,
                "description": desc or f"Codex 技能：{sk_file.parent.name}",
                "source": "codex",
                "source_label": "Codex",
                "enabled": True,
                "editable": False,
                "toggleable": False,
                "importable": True,
                "content": content,
                "path": str(sk_file.parent),
                "badge": "系统内置" if is_sys else "个人技能",
            })

    return apps, mcps, skills


def _estimate_tokens(text):
    raw = str(text or "").strip()
    if not raw:
        return 0
    # Mixed CJK + ASCII heuristic (~1.5 chars/tok for CJK, ~4 chars/tok for ASCII)
    cjk = sum(1 for ch in raw if "\u4e00" <= ch <= "\u9fff")
    other = len(raw) - cjk
    return max(1, int(round(cjk / 1.45 + other / 3.8)))


def _parse_rule_md(path_obj):
    """Parse an Antigravity/plugin rule Markdown file, returning (title, desc, trigger, body)."""
    try:
        raw = path_obj.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return path_obj.stem, "", "always_on", ""
    title = path_obj.stem
    desc = ""
    trigger = "always_on"
    body = raw
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            fm = parts[1]
            body = parts[2].lstrip("\r\n")
            m_t = re.search(r'(?m)^trigger:\s*["\']?(.+?)["\']?\s*$', fm)
            m_d = re.search(r'(?m)^description:\s*["\']?(.+?)["\']?\s*$', fm)
            if m_t:
                trigger = m_t.group(1).strip().lower()
            if m_d:
                desc = m_d.group(1).strip()
    for ln in body.splitlines():
        s = ln.strip()
        if s.startswith("# "):
            heading = s.lstrip("#").strip()
            if heading and heading.lower() not in ("agents.md", "gemini.md", "claude.md"):
                title = heading
            break
    if not desc:
        for ln in body.splitlines():
            s = ln.strip().lstrip("#- *>").strip()
            if s and not s.startswith("---"):
                desc = s[:140]
                break
    return title, desc, trigger, body.strip()[:24000]


def _get_ext_toggles(storage):
    if storage is None:
        return {}
    raw = storage.get_config("workbench_ext_toggles", {})
    return dict(raw) if isinstance(raw, dict) else {}


def toggle_external_extension(storage, ext_id, enabled=None):
    key = str(ext_id or "").strip()
    if not key:
        raise ValueError("扩展 ID 不能为空")
    toggles = _get_ext_toggles(storage)
    cur = bool(toggles.get(key, True))
    nxt = (not cur) if enabled is None else bool(enabled)
    toggles[key] = nxt
    storage.set_config("workbench_ext_toggles", toggles)
    return {"id": key, "enabled": nxt}


def _read_agy_plugin_enabled_map(gem_dir):
    cfg_path = gem_dir / "config" / "config.json"
    out = {}
    if not cfg_path.is_file():
        return out
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8", errors="replace"))
        plugins = data.get("plugins") if isinstance(data, dict) else {}
        if isinstance(plugins, dict):
            for slug, meta in plugins.items():
                if isinstance(meta, dict) and "enabled" in meta:
                    out[str(slug)] = bool(meta["enabled"])
    except Exception:
        pass
    return out


def _format_progressive_skill_line(name, desc, sk_file):
    short_desc = re.sub(r"\s+", " ", str(desc or "")).strip()[:160]
    return f"- `{name}`：{short_desc}（路径：`{sk_file}`）"


def _discover_workspace_extensions(workspace_dir, storage=None):
    """Discover repo-scoped MCPs, skills, and rules inside the active workspace."""
    mcps = []
    skills = []
    rules = []
    if not workspace_dir:
        return mcps, skills, rules
    try:
        ws = Path(str(workspace_dir)).resolve()
    except Exception:
        return mcps, skills, rules
    if not ws.is_dir():
        return mcps, skills, rules

    toggles = _get_ext_toggles(storage)
    ws_label = ws.name or str(ws)

    # 1. 仓库专属 MCP：.mcp.json / .agents/mcp_config.json / .gemini/mcp_config.json
    seen_mcp = set()
    for rel in (".mcp.json", ".agents/mcp_config.json", ".gemini/mcp_config.json"):
        mp = ws / rel
        if not mp.is_file():
            continue
        try:
            data = json.loads(mp.read_text(encoding="utf-8", errors="replace"))
            servers = data.get("mcpServers") if isinstance(data, dict) else {}
            if isinstance(servers, dict):
                for sname in sorted(servers.keys()):
                    if sname in seen_mcp:
                        continue
                    seen_mcp.add(sname)
                    mcps.append({
                        "id": f"ws-mcp:{sname}",
                        "name": sname,
                        "description": f"当前仓库（{ws_label}）在 {rel} 中按需启用的专属 MCP",
                        "source": "workspace",
                        "source_label": "当前仓库",
                        "scope": "workspace",
                        "enabled": True,
                        "editable": False,
                        "toggleable": False,
                        "path": str(mp),
                        "badge": f"仓库专属 · {rel}",
                    })
        except Exception:
            pass

    # 2. 仓库专属按需技能：.agents/skills/*/SKILL.md 或 .agent/skills/*/SKILL.md
    seen_sk = set()
    for rel_dir in (".agents/skills", ".agent/skills"):
        sroot = ws / rel_dir
        if not sroot.is_dir():
            continue
        for sk_file in sorted(sroot.rglob("SKILL.md")):
            name, desc, content = _parse_skill_md(sk_file)
            skey = name.lower()
            if skey in seen_sk:
                continue
            seen_sk.add(skey)
            sid = f"ws-skill:{ws_label}:{sk_file.parent.name}"
            idx_line = _format_progressive_skill_line(name, desc or f"仓库技能：{sk_file.parent.name}", sk_file)
            skills.append({
                "id": sid,
                "name": name,
                "description": desc or f"当前仓库（{ws_label}）按需技能：{sk_file.parent.name}",
                "source": "workspace",
                "source_label": "当前仓库",
                "scope": "workspace",
                "enabled": bool(toggles.get(sid, True)),
                "editable": False,
                "toggleable": True,
                "shared_inject": True,
                "progressive": True,
                "importable": False,
                "content": content,
                "skill_file": str(sk_file),
                "tokens": _estimate_tokens(idx_line),
                "full_tokens": _estimate_tokens(content),
                "path": str(sk_file.parent),
                "badge": "仓库专属 · 按需加载",
            })

    # 3. 仓库专属规则：.agents/rules/*.md
    rules_dir = ws / ".agents" / "rules"
    if rules_dir.is_dir():
        for rfile in sorted(rules_dir.glob("*.md")):
            rname, rdesc, rtrig, rbody = _parse_rule_md(rfile)
            if not rbody:
                continue
            rid = f"ws-rule:{ws_label}:{rfile.stem}"
            rules.append({
                "id": rid,
                "name": rname,
                "description": rdesc or f"当前仓库（{ws_label}）专属规则：{rfile.name}",
                "content": rbody,
                "tokens": _estimate_tokens(rbody),
                "trigger": rtrig,
                "source": "workspace",
                "source_label": "当前仓库",
                "scope": "workspace",
                "enabled": bool(toggles.get(rid, True)),
                "editable": False,
                "toggleable": True,
                "shared_inject": True,
                "path": str(rfile),
                "badge": "仓库专属规则",
            })

    return mcps, skills, rules


def _discover_antigravity(storage=None):
    apps = []
    mcps = []
    skills = []
    rules = []
    seen_app_ids = set()
    seen_skill_keys = set()
    seen_mcp_names = set()
    toggles = _get_ext_toggles(storage)
    home = Path.home()
    gem_dir = home / ".gemini"
    if not gem_dir.is_dir():
        return apps, mcps, skills, rules
    plugin_enabled_map = _read_agy_plugin_enabled_map(gem_dir)

    # 1. 扫描 Antigravity 全局规则（~/.gemini/config/rules/*.md）
    global_rules_dir = gem_dir / "config" / "rules"
    if global_rules_dir.is_dir():
        for rfile in sorted(global_rules_dir.glob("*.md")):
            rname, rdesc, rtrig, rbody = _parse_rule_md(rfile)
            if not rbody:
                continue
            rid = f"agy-global-rule:{rfile.stem}"
            rules.append({
                "id": rid,
                "name": rname,
                "description": rdesc or f"Antigravity 全局规则：{rfile.name}",
                "content": rbody,
                "tokens": _estimate_tokens(rbody),
                "trigger": rtrig,
                "source": "antigravity",
                "source_label": "Antigravity",
                "enabled": bool(toggles.get(rid, True)),
                "editable": False,
                "toggleable": True,
                "shared_inject": True,
                "path": str(rfile),
                "badge": "全局规则 · 跨全模型",
            })

    # 2. 扫描 Antigravity 用户插件（~/.gemini/config/plugins）与内置扩展
    plugin_roots = [
        (gem_dir / "config" / "plugins", "扩展插件", True),
        (gem_dir / "antigravity" / "builtin" / "plugins", "内置扩展", False),
    ]
    for plugins_dir, badge_label, is_user_plugin_root in plugin_roots:
        if not plugins_dir.is_dir():
            continue
        for pdir in sorted(plugins_dir.iterdir()):
            if not pdir.is_dir():
                continue
            app_id = f"agy-plugin:{pdir.name}"
            if app_id in seen_app_ids:
                continue
            seen_app_ids.add(app_id)
            pname = "蜂群协作 (Swarm)" if pdir.name == "swarm" else pdir.name
            pdesc = "解锁多智能体蜂群并行协作能力" if pdir.name == "swarm" else f"Antigravity 插件：{pname}"
            for mf_name in ("plugin.json", "manifest.json", ".claude-plugin/plugin.json"):
                manifest = pdir / mf_name
                if manifest.is_file():
                    try:
                        data = json.loads(manifest.read_text(encoding="utf-8", errors="replace"))
                        if data.get("displayName"):
                            pname = str(data["displayName"])
                        elif data.get("name"):
                            pname = str(data["name"])
                        if data.get("description"):
                            pdesc = str(data["description"])
                    except Exception:
                        pass
                    break
            plugin_enabled = bool(plugin_enabled_map.get(pdir.name, True))
            apps.append({
                "id": app_id,
                "name": pname,
                "description": pdesc[:180],
                "source": "antigravity",
                "source_label": "Antigravity",
                "enabled": plugin_enabled,
                "editable": False,
                "toggleable": False,
                "path": str(pdir),
                "badge": badge_label,
            })

            # 插件内 MCP（支持 mcp.json 与 mcp_config.json）
            has_mcp_file = False
            for mcp_fname in ("mcp_config.json", "mcp.json"):
                mp = pdir / mcp_fname
                if mp.is_file():
                    has_mcp_file = True
                    try:
                        mdata = json.loads(mp.read_text(encoding="utf-8", errors="replace"))
                        servers = mdata.get("mcpServers") if isinstance(mdata, dict) else {}
                        if isinstance(servers, dict) and servers:
                            for sname in sorted(servers.keys()):
                                if sname not in seen_mcp_names:
                                    seen_mcp_names.add(sname)
                                    mcps.append({
                                        "id": f"agy-mcp:{pdir.name}:{sname}",
                                        "name": sname,
                                        "description": f"由 Antigravity 插件「{pname}」提供的 MCP 服务器",
                                        "source": "antigravity",
                                        "source_label": "Antigravity",
                                        "enabled": plugin_enabled,
                                        "editable": False,
                                        "toggleable": False,
                                        "path": str(mp),
                                        "badge": f"Plugin: {pdir.name}",
                                    })
                    except Exception:
                        pass
            if not has_mcp_file and "devtools" in pdir.name.lower():
                mcps.append({
                    "id": f"agy-mcp:{pdir.name}",
                    "name": f"{pdir.name} (MCP)",
                    "description": "由 Antigravity 插件提供的 MCP 服务器（需要调试前端时按需开启）",
                    "source": "antigravity",
                    "source_label": "Antigravity",
                    "enabled": plugin_enabled,
                    "editable": False,
                    "toggleable": False,
                    "path": str(pdir),
                    "badge": "插件 MCP",
                })

            # 插件内规则（~/.gemini/config/plugins/<name>/rules/*.md）
            rules_root = pdir / "rules"
            if is_user_plugin_root and plugin_enabled and rules_root.is_dir():
                for rfile in sorted(rules_root.glob("*.md")):
                    rname, rdesc, rtrig, rbody = _parse_rule_md(rfile)
                    if not rbody:
                        continue
                    rid = f"agy-plugin-rule:{pdir.name}:{rfile.stem}"
                    rules.append({
                        "id": rid,
                        "name": f"{rname} ({pdir.name})" if rname == rfile.stem else rname,
                        "description": rdesc or f"来自插件 {pdir.name} 的规则：{rfile.name}",
                        "content": rbody,
                        "tokens": _estimate_tokens(rbody),
                        "trigger": rtrig,
                        "source": "antigravity",
                        "source_label": "Antigravity",
                        "enabled": bool(toggles.get(rid, True)),
                        "editable": False,
                        "toggleable": True,
                        "shared_inject": True,
                        "path": str(rfile),
                        "badge": f"Plugin: {pdir.name} · 跨全模型",
                    })

            # 插件内技能（用户独立插件如 migrated-settings 采用渐进式按需索引注入，跨全模型共享并支持独立开关）
            sk_root = pdir / "skills"
            if sk_root.is_dir():
                is_shared_user_plugin = is_user_plugin_root and plugin_enabled and pdir.name != "chrome-devtools-plugin"
                for sk_file in sorted(sk_root.rglob("SKILL.md")):
                    name, desc, content = _parse_skill_md(sk_file)
                    skey = name.lower()
                    if skey in seen_skill_keys:
                        continue
                    seen_skill_keys.add(skey)
                    sid = f"agy-skill:{pdir.name}:{sk_file.parent.name}"
                    idx_line = _format_progressive_skill_line(name, desc or f"Antigravity 插件技能：{sk_file.parent.name}", sk_file)
                    skills.append({
                        "id": sid,
                        "name": name,
                        "description": desc or f"Antigravity 插件技能：{sk_file.parent.name}",
                        "source": "antigravity",
                        "source_label": "Antigravity",
                        "enabled": bool(toggles.get(sid, True)) if is_shared_user_plugin else plugin_enabled,
                        "editable": False,
                        "toggleable": is_shared_user_plugin,
                        "shared_inject": is_shared_user_plugin,
                        "progressive": is_shared_user_plugin,
                        "importable": (not is_shared_user_plugin) and plugin_enabled,
                        "content": content,
                        "skill_file": str(sk_file),
                        "tokens": _estimate_tokens(idx_line) if is_shared_user_plugin else _estimate_tokens(content),
                        "full_tokens": _estimate_tokens(content),
                        "path": str(sk_file.parent),
                        "badge": f"Plugin: {pdir.name} · 按需加载" if is_shared_user_plugin else f"Plugin: {pdir.name}",
                    })

    # 3. 扫描 Antigravity 全局内置技能与用户技能
    skill_roots = [
        (gem_dir / "antigravity" / "builtin" / "skills", "全局内置"),
        (gem_dir / "config" / "skills", "个人技能"),
        (gem_dir / "antigravity" / "skills", "个人技能"),
        (gem_dir / "skills", "个人技能"),
    ]
    for sroot, sbadge in skill_roots:
        if not sroot.is_dir():
            continue
        for sk_file in sorted(sroot.rglob("SKILL.md")):
            name, desc, content = _parse_skill_md(sk_file)
            skey = name.lower()
            if skey in seen_skill_keys:
                continue
            seen_skill_keys.add(skey)
            skills.append({
                "id": f"agy-builtin-skill:{sk_file.parent.name}",
                "name": name,
                "description": desc or f"Antigravity 技能：{sk_file.parent.name}",
                "source": "antigravity",
                "source_label": "Antigravity",
                "enabled": True,
                "editable": False,
                "toggleable": False,
                "importable": True,
                "content": content,
                "tokens": _estimate_tokens(content),
                "path": str(sk_file.parent),
                "badge": sbadge,
            })

    # 4. 扫描 Antigravity 全局 mcp_config.json（兼容 2.0 ~/.gemini/config/ 与旧版 ~/.gemini/antigravity/）
    for mcp_cfg in (gem_dir / "config" / "mcp_config.json", gem_dir / "antigravity" / "mcp_config.json"):
        if not mcp_cfg.is_file():
            continue
        try:
            data = json.loads(mcp_cfg.read_text(encoding="utf-8", errors="replace"))
            servers = data.get("mcpServers") if isinstance(data, dict) else {}
            if isinstance(servers, dict):
                for sname in sorted(servers.keys()):
                    if sname in seen_mcp_names:
                        continue
                    seen_mcp_names.add(sname)
                    mcps.append({
                        "id": f"agy-mcp-cfg:{sname}",
                        "name": sname,
                        "description": "Antigravity mcp_config.json 中配置的 MCP 服务器",
                        "source": "antigravity",
                        "source_label": "Antigravity",
                        "enabled": True,
                        "editable": False,
                        "toggleable": False,
                        "path": str(mcp_cfg),
                        "badge": "自定义 MCP",
                    })
        except Exception:
            pass

    return apps, mcps, skills, rules


def _discover_dsh():
    apps = []
    mcps = []
    skills = []
    dsh_home = Path.home() / ".dsh"
    candidate_dirs = [
        dsh_home / "profiles" / "node_modules" / "@deepseek-ai",
    ]
    dsh_bin = find_cli_binary("dsh")
    if dsh_bin:
        npm_root = Path(dsh_bin).resolve().parent / "node_modules" / "@deepseek-ai" / "dsh" / "node_modules" / "@deepseek-ai"
        candidate_dirs.insert(0, npm_root)

    installed_map = {}  # pkg_name -> Path
    for pkg_dir in candidate_dirs:
        if not pkg_dir.exists():
            continue
        try:
            for entry in pkg_dir.iterdir():
                if entry.name not in installed_map:
                    installed_map[entry.name] = entry
        except OSError:
            continue

    if not installed_map:
        return apps, mcps, skills

    profile_dir = str(dsh_home / "profiles") if (dsh_home / "profiles").is_dir() else str(dsh_home)
    for pkg_name, title, desc in DSH_CURATED_PLUGINS:
        if pkg_name in installed_map:
            apps.append({
                "id": f"dsh-plugin:{pkg_name}",
                "name": title,
                "description": f"{desc}（{pkg_name}）",
                "source": "dsh",
                "source_label": "DeepSeek Harness",
                "enabled": True,
                "editable": False,
                "toggleable": False,
                "path": profile_dir,
                "badge": "DSH 插件",
            })

    if "dsh-mcp-client" in installed_map:
        mcps.append({
            "id": "dsh-mcp:client",
            "name": "dsh-mcp-client",
            "description": "DeepSeek Harness 内置 MCP 客户端，可在 dsh --profile acp 中接入外部 MCP 工具",
            "source": "dsh",
            "source_label": "DeepSeek Harness",
            "enabled": True,
            "editable": False,
            "toggleable": False,
            "path": profile_dir,
            "badge": "DSH MCP",
        })

    if "dsh-skill" in installed_map or "dsh-tool-skill" in installed_map:
        skills.append({
            "id": "dsh-skill:runtime",
            "name": "DeepSeek Harness 技能加载器",
            "description": "在 DeepSeek Harness (dsh) 引擎中自动加载本地工作区与用户目录技能 (dsh-tool-skill)",
            "source": "dsh",
            "source_label": "DeepSeek Harness",
            "enabled": True,
            "editable": False,
            "toggleable": False,
            "importable": False,
            "content": "",
            "path": str(dsh_home),
            "badge": "内置技能引擎",
        })

    return apps, mcps, skills


def list_workbench_skills(storage):
    raw = storage.get_config("workbench_skills", [])
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        content_str = str(item.get("content") or "").strip()
        out.append({
            "id": str(item["id"]),
            "name": str(item.get("name") or "未命名技能").strip(),
            "description": str(item.get("description") or "").strip(),
            "content": content_str,
            "tokens": _estimate_tokens(content_str),
            "enabled": bool(item.get("enabled", True)),
            "source": "workbench",
            "source_label": "工作台共享",
            "editable": True,
            "toggleable": True,
            "importable": False,
            "path": "",
            "badge": "跨全模型生效",
        })
    return out


def save_workbench_skill(storage, data):
    name = str(data.get("name") or "").strip()
    content = str(data.get("content") or "").strip()
    if not name:
        raise ValueError("技能名称不能为空")
    if not content:
        raise ValueError("技能指令内容不能为空")
    desc = str(data.get("description") or "").strip()
    if not desc:
        first = content.splitlines()[0].lstrip("#- *").strip()
        desc = first[:120]
    enabled = bool(data.get("enabled", True))
    skill_id = str(data.get("id") or "").strip()

    items = storage.get_config("workbench_skills", [])
    if not isinstance(items, list):
        items = []

    saved = None
    if skill_id:
        for item in items:
            if isinstance(item, dict) and str(item.get("id")) == skill_id:
                item["name"] = name
                item["description"] = desc
                item["content"] = content[:16000]
                item["enabled"] = enabled
                saved = dict(item)
                break
    if saved is None:
        skill_id = f"wb-skill-{secrets.token_hex(4)}"
        saved = {
            "id": skill_id,
            "name": name,
            "description": desc,
            "content": content[:16000],
            "enabled": enabled,
        }
        items.insert(0, saved)

    storage.set_config("workbench_skills", items)
    return saved


def toggle_workbench_skill(storage, skill_id, enabled=None):
    items = storage.get_config("workbench_skills", [])
    if not isinstance(items, list):
        raise KeyError(skill_id)
    for item in items:
        if isinstance(item, dict) and str(item.get("id")) == str(skill_id):
            item["enabled"] = (not bool(item.get("enabled", True))) if enabled is None else bool(enabled)
            storage.set_config("workbench_skills", items)
            return dict(item)
    raise KeyError(skill_id)


def delete_workbench_skill(storage, skill_id):
    items = storage.get_config("workbench_skills", [])
    if not isinstance(items, list):
        return False
    new_items = [item for item in items if not (isinstance(item, dict) and str(item.get("id")) == str(skill_id))]
    if len(new_items) == len(items):
        return False
    storage.set_config("workbench_skills", new_items)
    return True


def _norm_ext_key(name):
    return str(name or "").strip().lower()


def _resolve_layered_extensions(wb_skills, ws_skills, a_skills, ws_rules, a_rules):
    """Apply nearest-layer-wins shadowing: workspace > workbench > global plugin.

    Returns dict with active lists (deduplicated) and mutated item copies carrying
    ``shadowed_by`` for items overridden by a nearer enabled layer.
    """
    ws_s = [dict(x) for x in (ws_skills or [])]
    wb_s = [dict(x) for x in (wb_skills or [])]
    ag_s = [dict(x) for x in (a_skills or [])]
    ws_r = [dict(x) for x in (ws_rules or [])]
    ag_r = [dict(x) for x in (a_rules or [])]

    skill_winners = {}  # norm_name -> layer_label
    active_ws_skills = []
    active_wb_skills = []
    active_ag_skills = []

    for s in ws_s:
        key = _norm_ext_key(s.get("name"))
        if s.get("shared_inject") and s.get("enabled") and key:
            if key not in skill_winners:
                skill_winners[key] = "当前项目"
                active_ws_skills.append(s)
            else:
                s["shadowed_by"] = skill_winners[key]

    for s in wb_s:
        key = _norm_ext_key(s.get("name"))
        if s.get("enabled") and s.get("content") and key:
            if key in skill_winners:
                s["shadowed_by"] = skill_winners[key]
            else:
                skill_winners[key] = "工作台共享"
                active_wb_skills.append(s)

    for s in ag_s:
        key = _norm_ext_key(s.get("name"))
        if s.get("shared_inject") and s.get("enabled") and key:
            if key in skill_winners:
                s["shadowed_by"] = skill_winners[key]
            else:
                skill_winners[key] = "全局插件"
                active_ag_skills.append(s)

    rule_winners = {}
    active_rules = []
    for r in ws_r:
        key = _norm_ext_key(r.get("name"))
        if r.get("enabled") and r.get("shared_inject") and r.get("content") and r.get("trigger", "always_on") == "always_on":
            if key and key in rule_winners:
                r["shadowed_by"] = rule_winners[key]
            else:
                if key:
                    rule_winners[key] = "当前项目"
                active_rules.append(r)

    for r in ag_r:
        key = _norm_ext_key(r.get("name"))
        if r.get("enabled") and r.get("shared_inject") and r.get("content") and r.get("trigger", "always_on") == "always_on":
            if key and key in rule_winners:
                r["shadowed_by"] = rule_winners[key]
            else:
                if key:
                    rule_winners[key] = "全局规则"
                active_rules.append(r)

    return {
        "ws_skills": ws_s,
        "wb_skills": wb_s,
        "a_skills": ag_s,
        "ws_rules": ws_r,
        "a_rules": ag_r,
        "active_wb_skills": active_wb_skills,
        "active_progressive_skills": active_ws_skills + active_ag_skills,
        "active_rules": active_rules,
    }


def _strip_plan_confirmation_clause(body):
    """Remove 'confirm plan before multi-file coding' clauses when workbench collaboration already has a coordinator."""
    out = []
    for ln in str(body or "").splitlines():
        if ("先输出" in ln or "先给" in ln or "先定方案" in ln) and ("确认" in ln or "动手" in ln) and ("计划" in ln or "方案" in ln):
            continue
        out.append(ln)
    return "\n".join(out).strip()


def get_enabled_rules_prompt(storage, provider_kind="", workspace_dir=None, strip_plan_gate=False):
    """Build Markdown block of enabled global, user-plugin & workspace rules (workspace shadows global)."""
    # Antigravity (agy) 原生已加载 ~/.gemini/config/rules、plugins/*/rules 与 .agents/rules，跳过重复注入节省 Token
    if str(provider_kind or "").strip().lower() == "gemini_cli":
        return ""
    _, _, _, agy_rules = _discover_antigravity(storage)
    _, _, ws_rules = _discover_workspace_extensions(workspace_dir, storage)
    resolved = _resolve_layered_extensions([], [], [], ws_rules, agy_rules)
    enabled = resolved["active_rules"]
    if not enabled:
        return ""
    blocks = []
    total_chars = 0
    for r in enabled[:12]:
        body = str(r["content"]).strip()
        if strip_plan_gate:
            body = _strip_plan_confirmation_clause(body)
        if not body:
            continue
        if total_chars + len(body) > 28000:
            body = body[: max(0, 28000 - total_chars)]
        if not body:
            break
        blocks.append(f"### 规则：{r['name']}\n{body}")
        total_chars += len(body)
    if not blocks:
        return ""
    return "【已启用的全局与仓库规则（请严格遵循）】\n\n" + "\n\n".join(blocks)


def get_enabled_skills_prompt(storage, provider_kind="", workspace_dir=None):
    """Build prompt block with layered shadowing: workspace > workbench > global plugin."""
    wb_skills = list_workbench_skills(storage)
    # Antigravity (agy) 原生已渐进加载 ~/.gemini/config/plugins/*/skills 与 .agents/skills
    is_agy = str(provider_kind or "").strip().lower() == "gemini_cli"
    _, _, a_skills, _ = ([], [], [], []) if is_agy else _discover_antigravity(storage)
    _, ws_skills, _ = _discover_workspace_extensions(workspace_dir, storage)
    resolved = _resolve_layered_extensions(wb_skills, ws_skills, a_skills, [], [])
    wb_enabled = resolved["active_wb_skills"]
    progressive_skills = [] if is_agy else resolved["active_progressive_skills"]

    sections = []
    if wb_enabled:
        inline_blocks = [f"### 技能：{s['name']}\n{s['content'][:6000]}" for s in wb_enabled[:12]]
        sections.append("【已启用的工作台共享技能（请结合任务遵循）】\n\n" + "\n\n".join(inline_blocks))
    if progressive_skills:
        lines = [
            _format_progressive_skill_line(
                s["name"],
                s.get("description") or "",
                s.get("skill_file") or s.get("path") or "",
            )
            for s in progressive_skills[:24]
        ]
        sections.append(
            "【按需技能索引（仅在当前任务明确匹配时，用文件工具读取对应 SKILL.md 后再执行；无关任务无需读取）】\n"
            + "\n".join(lines)
        )
    return "\n\n".join(sections)


def get_injected_context_tokens(storage, workspace_dir=None):
    """Estimate actual per-turn tokens of active (non-shadowed) rules + skills."""
    wb_skills = list_workbench_skills(storage)
    _, _, a_skills, a_rules = _discover_antigravity(storage)
    _, ws_skills, ws_rules = _discover_workspace_extensions(workspace_dir, storage)
    resolved = _resolve_layered_extensions(wb_skills, ws_skills, a_skills, ws_rules, a_rules)
    total = 0
    for s in resolved["active_wb_skills"]:
        total += int(s.get("tokens") or 0)
    for s in resolved["active_progressive_skills"]:
        total += int(s.get("tokens") or 0)
    for r in resolved["active_rules"]:
        total += int(r.get("tokens") or 0)
    return total


def list_extensions(storage, workspace_dir=None):
    wb_skills = list_workbench_skills(storage)
    c_apps, c_mcps, c_skills = _discover_codex()
    a_apps, a_mcps, a_skills, a_rules = _discover_antigravity(storage)
    d_apps, d_mcps, d_skills = _discover_dsh()
    ws_mcps, ws_skills, ws_rules = _discover_workspace_extensions(workspace_dir, storage)

    resolved = _resolve_layered_extensions(wb_skills, ws_skills, a_skills, ws_rules, a_rules)
    apps = c_apps + a_apps + d_apps
    mcps = ws_mcps + c_mcps + a_mcps + d_mcps
    skills = resolved["wb_skills"] + resolved["ws_skills"] + resolved["a_skills"] + c_skills + d_skills
    rules = resolved["ws_rules"] + resolved["a_rules"]

    dsh_bin = find_cli_binary("dsh")
    providers = storage.list_providers(include_secrets=False)
    dsh_enabled_in_wb = any((p.get("kind") == "dsh_cli" or p.get("preset") == "dsh_cli") for p in providers)

    budget_items = []
    for r in resolved["active_rules"]:
        budget_items.append({"id": r["id"], "name": f"规则：{r['name']}", "tokens": int(r.get("tokens") or 0)})
    for s in resolved["active_wb_skills"]:
        budget_items.append({"id": s["id"], "name": f"技能：{s['name']}", "tokens": int(s.get("tokens") or 0)})
    for s in resolved["active_progressive_skills"]:
        tag = "仓库按需技能" if s.get("scope") == "workspace" else "按需技能索引"
        budget_items.append({"id": s["id"], "name": f"{tag}：{s['name']}", "tokens": int(s.get("tokens") or 0)})
    budget_used = sum(x["tokens"] for x in budget_items)

    return {
        "workspace_dir": str(workspace_dir or ""),
        "apps": apps,
        "mcps": mcps,
        "skills": skills,
        "rules": rules,
        "templates": SKILL_TEMPLATES,
        "token_budget": {
            "limit": 20000,
            "used": budget_used,
            "percent": round(min(100.0, (budget_used / 20000.0) * 100.0), 1),
            "items": budget_items,
        },
        "engines": {
            "codex_installed": bool(find_cli_binary("codex")),
            "agy_installed": bool(find_cli_binary("agy")),
            "dsh_installed": bool(dsh_bin),
            "dsh_enabled_in_wb": dsh_enabled_in_wb,
        },
        "summary": {
            "apps": len(apps),
            "mcps": len(mcps),
            "skills": len(skills),
            "rules": len(rules),
            "workbench_skills_enabled": len(budget_items),
        },
    }


def is_allowed_extension_path(path_str):
    try:
        target = Path(str(path_str or "")).resolve()
    except Exception:
        return None
    home = Path.home().resolve()
    allowed_roots = [home / ".codex", home / ".gemini", home / ".dsh"]
    for root in allowed_roots:
        if target == root or root in target.parents:
            if target.exists():
                return target if target.is_dir() else target.parent
    return None
