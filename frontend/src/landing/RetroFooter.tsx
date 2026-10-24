/** The foot: the sections, the version, back to top. No visitor counter: it would be made up. */
import { Link } from "react-router-dom";

import { VERSION } from "./desktop/windows";
import { useFx } from "./fx";
import { SECTIONS, scrollToSection } from "./RetroNavigation";

export default function RetroFooter() {
  const fx = useFx();
  return (
    <footer className="rl-footer">
      <p className="rl-footer-made">NOINDEX, NOFOLLOW, NO PROBLEM</p>
      <nav className="rl-footer-links" aria-label="Footer">
        {SECTIONS.map((s) => (
          <button key={s.id} type="button" onClick={() => scrollToSection(s.id, fx.motion)}>
            {s.label}
          </button>
        ))}
        <Link to="/login">Log in</Link>
      </nav>
      <p className="rl-footer-ver">PBNify v{VERSION} · © {new Date().getFullYear()} Mykola Yaremchuk</p>
      <button type="button" className="rl-btn rl-top" onClick={() => scrollTo({ top: 0, behavior: fx.motion ? "smooth" : "auto" })}>
        ▲ BACK TO TOP
      </button>
    </footer>
  );
}
