import { STALE_AFTER_SEC } from "../utils/flash";

/** Bolinha do "Ao vivo": pulsa a cada atualização que chegou de fato e fica âmbar se o dado parar. */
export default function LiveDot({ tick, ageSec }) {
    const stale = ageSec !== null && ageSec >= STALE_AFTER_SEC;
    const title = ageSec === null ? "Aguardando o primeiro dado" : stale ? `Sem dado novo há ${ageSec} s` : `Último dado há ${ageSec} s`;
    return (
        <span className="mw-livedot" data-state={stale ? "stale" : "ok"} title={title} data-testid="live-dot">
            <span key={tick} className="mw-livedot-ping" />
            <span className="mw-livedot-core" />
        </span>
    );
}
