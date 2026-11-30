import { Fragment } from "react";
import { ADMIN_SECTIONS, hrefForPage } from "./adminPages";
import { useOpenPostCount } from "../marketing/useOpenPostCount";

// Moldura da área administrativa: sidebar com as seções (Logins, Marketing > Publicações e Criar, Pagamentos) e a tela ao lado.
// Itens seguidos com o mesmo `group` ganham um rótulo (uma vez) e ficam recuados. Em tela estreita o sidebar vira uma
// faixa horizontal no topo e o rótulo de grupo some. Quem manda na lista é ADMIN_PAGES.
const CSS = `
.mw-admin-layout{display:flex;align-items:flex-start;min-height:calc(100vh - 36px)}
.mw-admin-side{flex:0 0 190px;width:190px;position:sticky;top:36px;align-self:flex-start;box-sizing:border-box;padding:16px 10px;border-right:1px solid var(--mw-hairline);min-height:calc(100vh - 36px)}
.mw-admin-side-title{margin:0 8px 10px;font-size:11px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:var(--mw-text-3)}
.mw-admin-side-list{display:flex;flex-direction:column;gap:2px}
.mw-admin-side-group{margin:12px 8px 4px;font-size:11px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:var(--mw-text-3)}
.mw-admin-side a.mw-admin-side-sub{padding-left:20px}
.mw-admin-side a{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:8px 10px;border-radius:6px;font-size:13px;font-weight:600;text-decoration:none;color:var(--mw-text-2);white-space:nowrap}
.mw-admin-side a:hover{background:var(--mw-card);color:var(--mw-text-1)}
.mw-admin-side a[aria-current="page"]{background:var(--mw-accent);color:var(--mw-accent-on)}
.mw-admin-content{flex:1 1 auto;min-width:0}
@media (max-width:760px){
  .mw-admin-layout{flex-direction:column}
  .mw-admin-side{flex:none;width:100%;position:static;min-height:0;border-right:0;border-bottom:1px solid var(--mw-hairline);padding:8px 10px}
  .mw-admin-side-title{display:none}
  .mw-admin-side-list{flex-direction:row;overflow-x:auto}
  .mw-admin-side-group{display:none}
  .mw-admin-side a.mw-admin-side-sub{padding-left:10px}
}
`;

export default function AdminLayout({ current, children }) {
    const openPosts = useOpenPostCount(true);
    return (
        <div className="mw-admin-layout" data-testid="admin-layout">
            <style>{CSS}</style>
            <aside className="mw-admin-side">
                <h2 className="mw-admin-side-title">Administração</h2>
                <nav aria-label="Seções da administração" data-testid="admin-sidebar" className="mw-admin-side-list">
                    {ADMIN_SECTIONS.map((p, i) => (
                        <Fragment key={p.key}>
                            {p.group && p.group !== ADMIN_SECTIONS[i - 1]?.group && (
                                <div className="mw-admin-side-group" data-testid={`admin-sidebar-group-${p.group.toLowerCase()}`}>{p.group}</div>
                            )}
                            <a
                                href={hrefForPage(p)}
                                className={p.group ? "mw-admin-side-sub" : undefined}
                                data-testid={`admin-sidebar-${p.key}`}
                                aria-current={p.key === current ? "page" : undefined}
                            >
                                <span>{p.label}</span>
                                {p.key === "marketingCreate" && openPosts > 0 && (
                                    <span
                                        data-testid="admin-sidebar-marketing-open"
                                        title={`${openPosts} ${openPosts === 1 ? "publicação em aberto" : "publicações em aberto"}`}
                                        style={{ minWidth: 16, padding: "0 5px", borderRadius: 999, background: "var(--mw-flip)", color: "var(--mw-bg)", fontSize: 10, fontWeight: 800, textAlign: "center", lineHeight: "16px" }}
                                    >
                                        {openPosts}
                                    </span>
                                )}
                            </a>
                        </Fragment>
                    ))}
                </nav>
            </aside>
            <div className="mw-admin-content">{children}</div>
        </div>
    );
}
