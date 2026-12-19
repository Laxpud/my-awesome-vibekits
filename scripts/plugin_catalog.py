"""读取并校验仓库级插件 catalog。

catalog 是本市场的来源与收录元数据入口；外部插件的发布以独立仓库为准。
生成器与安装检查通过本模块解析外部目标，避免各自维护插件常量。
"""

from __future__ import annotations

from copy import deepcopy
import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Iterable


CATALOG_PATH = Path("plugin-catalog.json")
CODEX_MARKETPLACE_PATH = Path(".agents/plugins/marketplace.json")
DSH_INDEX_PATH = Path("dsh/index.json")
CLAUDE_MARKETPLACE_PATH = Path(".claude-plugin/marketplace.json")
SEMVER_PATTERN = re.compile(
    r"^(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)
ID_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
# 市场展示只接收可独立携带的字段；包内图片路径仍由安装后的 manifest 解析。
CODEX_INTERFACE_METADATA_FIELDS = (
    "displayName", "shortDescription", "longDescription", "developerName",
    "category", "capabilities", "websiteURL", "websiteUrl", "defaultPrompt",
    "brandColor", "privacyPolicyURL", "privacyPolicyUrl", "termsOfServiceURL",
    "termsOfServiceUrl", "composerIconUrl", "logoUrl", "logoUrlDark", "screenshotUrls",
)
MANIFEST_METADATA_FIELDS = ("author", "homepage", "repository", "license")
ANTIGRAVITY_MANIFEST_PATHS = ("plugin.json", ".antigravity-plugin/plugin.json")


class CatalogError(RuntimeError):
    """表示 catalog 或其引用的插件内容违反分发契约。"""


def _string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CatalogError(f"{field}: expected a non-empty string")
    return value.strip()


def _mapping(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CatalogError(f"{field}: expected an object")
    return value


def _string_list(value: Any, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise CatalogError(f"{field}: expected a non-empty string array")
    return tuple(_string(item, f"{field}[{index}]") for index, item in enumerate(value))


def _safe_relative(value: str, field: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if path.is_absolute() or not path.parts or ".." in path.parts or "." in path.parts:
        raise CatalogError(f"{field}: path must stay inside the plugin root: {value!r}")
    if "\\" in value:
        raise CatalogError(f"{field}: path must use POSIX separators: {value!r}")
    return path


@dataclass(frozen=True)
class SkillSpec:
    """catalog 中一个技能的稳定身份和插件内相对路径。"""

    id: str
    path: PurePosixPath


@dataclass(frozen=True)
class PluginSpec:
    """独立 GitHub 插件的来源、完整技能清单和市场展示快照。"""

    id: str
    version: str
    description: str
    category: str
    keywords: tuple[str, ...]
    skills: tuple[SkillSpec, ...]
    codex: dict[str, Any]
    claude: dict[str, Any]
    github: dict[str, str]
    manifest_metadata: dict[str, Any] | None = None
    dsh: dict[str, Any] | None = None
    antigravity: dict[str, Any] | None = None

    @property
    def antigravity_install_url(self) -> str | None:
        """返回 Antigravity 独立仓库直装所需的 GitHub URL。"""
        if self.antigravity is None:
            return None
        return f"https://github.com/{self.github['repo']}"

    @property
    def source(self) -> dict[str, str]:
        """返回 Claude 来源；GitHub 条目指向独立仓库根目录。"""
        return {"source": "github", **self.github}

    @property
    def codex_source(self) -> dict[str, str]:
        """将同一 GitHub 来源转换成 Codex 的 url 格式。"""
        return {
            "source": "url",
            "url": f"https://github.com/{self.github['repo']}.git",
            **({"ref": self.github["ref"]} if "ref" in self.github else {}),
        }

    @property
    def required_skills(self) -> tuple[Path, ...]:
        """列出 catalog 承诺的全部技能入口，路径相对于各插件根目录。"""

        return tuple(
            Path(skill.path.as_posix()) / "SKILL.md" for skill in self.skills
        )


@dataclass(frozen=True)
class PluginCatalog:
    """已完成结构和跨插件冲突校验的 catalog。"""

    marketplace: dict[str, Any]
    publisher: dict[str, Any]
    plugins: tuple[PluginSpec, ...]

    @property
    def marketplace_id(self) -> str:
        return _string(self.marketplace.get("id"), "marketplace.id")

    def select(self, plugin_ids: Iterable[str] | None = None) -> tuple[PluginSpec, ...]:
        requested = tuple(plugin_ids or ())
        if not requested:
            return self.plugins
        by_id = {plugin.id: plugin for plugin in self.plugins}
        unknown = [plugin_id for plugin_id in requested if plugin_id not in by_id]
        if unknown:
            raise CatalogError("unknown plugin ID(s): " + ", ".join(unknown))
        if len(set(requested)) != len(requested):
            raise CatalogError("plugin selection contains duplicate IDs")
        return tuple(by_id[plugin_id] for plugin_id in requested)


def load_catalog(root: Path, path: Path = CATALOG_PATH) -> PluginCatalog:
    """加载 catalog，并在访问任何生成物前验证全部身份与路径。"""

    catalog_file = root / path
    try:
        raw = json.loads(catalog_file.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise CatalogError(f"missing catalog: {path}") from error
    except json.JSONDecodeError as error:
        raise CatalogError(
            f"invalid JSON: {path}:{error.lineno}:{error.colno}: {error.msg}"
        ) from error
    return parse_catalog(raw)


def parse_catalog(raw: Any) -> PluginCatalog:
    """校验内存中的完整候选 catalog，使外部同步可在写入前发现跨插件冲突。"""

    data = _mapping(raw, str(CATALOG_PATH))
    if data.get("schemaVersion") != 1:
        raise CatalogError("schemaVersion: expected 1")
    marketplace = _mapping(data.get("marketplace"), "marketplace")
    publisher = _mapping(data.get("publisher"), "publisher")
    _string(marketplace.get("id"), "marketplace.id")
    _string(marketplace.get("displayName"), "marketplace.displayName")
    _string(marketplace.get("description"), "marketplace.description")
    _string(marketplace.get("owner"), "marketplace.owner")
    for field in ("name", "url", "homepage", "repository", "license"):
        _string(publisher.get(field), f"publisher.{field}")

    raw_plugins = data.get("plugins")
    if not isinstance(raw_plugins, list) or not raw_plugins:
        raise CatalogError("plugins: expected a non-empty array")

    plugins: list[PluginSpec] = []
    plugin_ids: set[str] = set()
    skill_ids: dict[str, str] = {}
    for index, raw_plugin in enumerate(raw_plugins):
        field = f"plugins[{index}]"
        item = _mapping(raw_plugin, field)
        plugin_id = _string(item.get("id"), f"{field}.id")
        if not ID_PATTERN.fullmatch(plugin_id):
            raise CatalogError(f"{field}.id: expected lower-case kebab-case")
        if plugin_id in plugin_ids:
            raise CatalogError(f"{field}.id: duplicate plugin ID {plugin_id!r}")
        plugin_ids.add(plugin_id)

        # 1. 市场只收录独立仓库；拒绝旧目录字段，避免重新接入本地快照。
        if "directory" in item:
            raise CatalogError(f"{field}.directory: local plugin packages are not supported")
        source = _mapping(item.get("source"), f"{field}.source")
        if set(source) - {"type", "repo", "ref"} or source.get("type") != "github":
            raise CatalogError(f"{field}.source: expected GitHub repo and optional ref")
        repo = _string(source.get("repo"), f"{field}.source.repo")
        repo_pattern = r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?/[A-Za-z0-9_.-]+"
        if (
            not re.fullmatch(repo_pattern, repo)
            or repo.split("/")[1] in {".", ".."}
            or repo.endswith(".git")
        ):
            raise CatalogError(f"{field}.source.repo: expected GitHub owner/repo without .git")
        github = {"repo": repo}
        if "ref" in source:
            ref = _string(source["ref"], f"{field}.source.ref")
            if ref.startswith("-") or any(char.isspace() or ord(char) < 32 for char in ref):
                raise CatalogError(f"{field}.source.ref: invalid Git ref")
            github["ref"] = ref

        version = _string(item.get("version"), f"{field}.version")
        if not SEMVER_PATTERN.fullmatch(version):
            raise CatalogError(f"{field}.version: expected SemVer")
        description = _string(item.get("description"), f"{field}.description")
        category = _string(item.get("category"), f"{field}.category")
        keywords = _string_list(item.get("keywords"), f"{field}.keywords")
        manifest_metadata = None
        if "manifestMetadata" in item:
            manifest_metadata = _mapping(item["manifestMetadata"], f"{field}.manifestMetadata")
            if set(manifest_metadata) - set(MANIFEST_METADATA_FIELDS):
                raise CatalogError(f"{field}.manifestMetadata: unsupported manifest field")
            for metadata_field, value in manifest_metadata.items():
                metadata_path = f"{field}.manifestMetadata.{metadata_field}"
                if metadata_field == "author":
                    author = _mapping(value, metadata_path)
                    _string(author.get("name"), f"{metadata_path}.name")
                    for author_field, author_value in author.items():
                        _string(author_value, f"{metadata_path}.{author_field}")
                else:
                    _string(value, metadata_path)

        # 2. 离线校验完整技能清单与跨插件冲突；实际文件交给外部包检查。
        raw_skills = item.get("skills")
        if not isinstance(raw_skills, list) or not raw_skills:
            raise CatalogError(f"{field}.skills: expected a non-empty array")
        skills: list[SkillSpec] = []
        for skill_index, raw_skill in enumerate(raw_skills):
            skill_field = f"{field}.skills[{skill_index}]"
            skill_data = _mapping(raw_skill, skill_field)
            skill_id = _string(skill_data.get("id"), f"{skill_field}.id")
            if not ID_PATTERN.fullmatch(skill_id):
                raise CatalogError(f"{skill_field}.id: expected lower-case kebab-case")
            collision_key = skill_id.casefold()
            if collision_key in skill_ids:
                raise CatalogError(
                    f"{skill_field}.id: Skill ID {skill_id!r} conflicts with "
                    f"plugin {skill_ids[collision_key]!r}"
                )
            skill_ids[collision_key] = plugin_id
            skill_path = _safe_relative(
                _string(skill_data.get("path"), f"{skill_field}.path"),
                f"{skill_field}.path",
            )
            expected_skill_path = PurePosixPath("skills") / skill_id
            if skill_path != expected_skill_path:
                raise CatalogError(
                    f"{skill_field}.path: expected {expected_skill_path.as_posix()!r}"
                )
            skills.append(SkillSpec(skill_id, skill_path))

        platforms = _mapping(item.get("platforms"), f"{field}.platforms")
        codex = _mapping(platforms.get("codex"), f"{field}.platforms.codex")
        claude = _mapping(platforms.get("claude"), f"{field}.platforms.claude")
        if not isinstance(codex.get("marketplaceMetadata", False), bool):
            raise CatalogError(
                f"{field}.platforms.codex.marketplaceMetadata: expected a boolean"
            )
        for codex_field in (
            "installation", "authentication", "displayName", "shortDescription",
            "longDescription",
        ):
            _string(codex.get(codex_field), f"{field}.platforms.codex.{codex_field}")
        _string_list(codex.get("defaultPrompt"), f"{field}.platforms.codex.defaultPrompt")
        for interface_field in CODEX_INTERFACE_METADATA_FIELDS:
            if interface_field not in codex:
                continue
            value = codex[interface_field]
            interface_path = f"{field}.platforms.codex.{interface_field}"
            if interface_field in {"defaultPrompt", "capabilities", "screenshotUrls"}:
                if not isinstance(value, list):
                    raise CatalogError(f"{interface_path}: expected a string array")
                for index, item_value in enumerate(value):
                    _string(item_value, f"{interface_path}[{index}]")
            else:
                _string(value, interface_path)
        _string(claude.get("category"), f"{field}.platforms.claude.category")
        _string_list(claude.get("tags"), f"{field}.platforms.claude.tags")
        if "author" in claude:
            author = _mapping(claude["author"], f"{field}.platforms.claude.author")
            _string(author.get("name"), f"{field}.platforms.claude.author.name")
            for author_field, author_value in author.items():
                _string(author_value, f"{field}.platforms.claude.author.{author_field}")

        # DSH 只输出明确的发布版本；空 versions 表示已开发但尚未发布的 bundle。
        dsh = None
        if "dsh" in platforms:
            # 旧 catalog 的插件级范围只用于迁移缺少 engines 的历史记录。
            # 在副本中展开，既不污染输入，也不让后续新范围覆盖旧版本。
            dsh = deepcopy(_mapping(platforms["dsh"], f"{field}.platforms.dsh"))
            package_name = _string(dsh.get("name"), f"{field}.platforms.dsh.name")
            if not re.fullmatch(r"(?:@[a-z0-9._-]+/)?[a-z0-9._-]+", package_name):
                raise CatalogError(f"{field}.platforms.dsh.name: invalid npm package name")
            if "engines" in dsh:
                _string(dsh["engines"], f"{field}.platforms.dsh.engines")
            legacy_engine = dsh.pop("engines", None)
            if "metadata" in dsh:
                metadata = _mapping(dsh["metadata"], f"{field}.platforms.dsh.metadata")
                if set(metadata) - {"description", "author", "homepage", "repository"}:
                    raise CatalogError("dsh.metadata: unsupported display field")
                for key, value in metadata.items():
                    if key == "repository":
                        repository = _mapping(value, "dsh.metadata.repository")
                        if set(repository) != {"url"} or repository["url"] != f"https://github.com/{repo}":
                            raise CatalogError("dsh.metadata.repository: expected the catalog repository URL")
                    else:
                        _string(value, f"dsh.metadata.{key}")
            versions = dsh.get("versions")
            if not isinstance(versions, list):
                raise CatalogError(f"{field}.platforms.dsh.versions: expected an array")
            seen_versions = set()
            for release in versions:
                release = _mapping(release, f"{field}.platforms.dsh.versions[]")
                version_text = _string(release.get("version"), "dsh.version")
                if not SEMVER_PATTERN.fullmatch(version_text) or version_text in seen_versions:
                    raise CatalogError("dsh.version: invalid or duplicate SemVer")
                seen_versions.add(version_text)
                if "engines" not in release and legacy_engine is not None:
                    release["engines"] = legacy_engine
                _string(release.get("engines"), "dsh.versions[].engines")
                if "publishEvidence" in release:
                    _string(release["publishEvidence"], "dsh.publishEvidence")
                stamp = release.get("publishTimestamp")
                if type(stamp) is not int or stamp <= 0:
                    raise CatalogError("dsh.publishTimestamp: expected positive Unix seconds")
                source_data = _mapping(release.get("source"), "dsh.source")
                # 当前仅生成本 catalog 的同仓库 Git 来源，避免维护第二套包身份。
                if source_data.get("type") != "git" or source_data.get("url") != f"https://github.com/{repo}":
                    raise CatalogError("dsh.source: expected the catalog repository Git URL")
                if not re.fullmatch(r"[0-9a-f]{40}", str(source_data.get("commit", ""))):
                    raise CatalogError("dsh.source.commit: expected a full Git SHA")
                if "path" in source_data:
                    _safe_relative(_string(source_data["path"], "dsh.source.path"), "dsh.source.path")

        # Antigravity 当前不支持第三方自定义市场；此处只登记独立仓库直装与 manifest 校验。
        antigravity = None
        if "antigravity" in platforms:
            antigravity = deepcopy(
                _mapping(platforms["antigravity"], f"{field}.platforms.antigravity")
            )
            if set(antigravity) != {"installMethod", "manifest"}:
                raise CatalogError(
                    f"{field}.platforms.antigravity: expected installMethod and manifest"
                )
            if antigravity.get("installMethod") != "github-url":
                raise CatalogError(
                    f"{field}.platforms.antigravity.installMethod: expected 'github-url'"
                )
            manifest = _string(
                antigravity.get("manifest"), f"{field}.platforms.antigravity.manifest"
            )
            if manifest not in ANTIGRAVITY_MANIFEST_PATHS:
                raise CatalogError(
                    f"{field}.platforms.antigravity.manifest: expected one of {ANTIGRAVITY_MANIFEST_PATHS}"
                )

        # 3. 保存可独立生成三端目录的收录快照，不访问插件源码。
        plugins.append(
            PluginSpec(
                plugin_id,
                version,
                description,
                category,
                keywords,
                tuple(skills),
                codex,
                claude,
                github,
                manifest_metadata,
                dsh,
                antigravity,
            )
        )

    return PluginCatalog(marketplace, publisher, tuple(plugins))
