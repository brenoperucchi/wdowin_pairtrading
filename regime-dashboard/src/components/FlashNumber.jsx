import { createElement, useEffect, useRef, useState } from "react";
import { flashDirection } from "../utils/flash";

/** Mostra um valor e faz um fade curto (verde se subiu, vermelho se caiu) a cada mudança real. */
export default function FlashNumber({ value, children, as: Tag = "span", className = "", style }) {
    const prev = useRef(value);
    const [flash, setFlash] = useState({ dir: "", n: 0 });

    useEffect(() => {
        const dir = flashDirection(prev.current, value);
        prev.current = value;
        if (dir) setFlash((f) => ({ dir, n: f.n + 1 }));
    }, [value]);

    // key novo a cada mudança: o navegador reinicia a animação mesmo com duas mudanças seguidas na mesma direção
    return createElement(
        Tag,
        { key: flash.n, className: `${className} ${flash.dir ? `mw-flash-${flash.dir}` : ""}`.trim(), style },
        children ?? value,
    );
}
