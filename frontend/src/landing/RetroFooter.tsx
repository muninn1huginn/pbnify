/** The foot: ASCII art, the sections, the version, the badges, back to top. No visitor counter: it would be made up. */
import { Link } from "react-router-dom";

import { VERSION } from "./desktop/windows";
import { useFx } from "./fx";
import { SECTIONS, scrollToSection } from "./RetroNavigation";

const BADGES = ["Y2K READY", "HTML 3.2", "800×600", "NO FRAMES", "UNDER CONSTRUCTION"];

export default function RetroFooter() {
  const fx = useFx();
  return (
    <footer className="rl-footer">
      <pre className="rl-ascii rl-footer-art" aria-hidden>{`  .--------.    ___________
  | PBNIFY |   |  _______  |   ~ the chaotic internet ~
  |  [==]  |   | |  >_   | |
  '--------'   | |_______| |   * build * generate * deploy *
               |___________|`}</pre>
      <p className="rl-footer-made">MADE FOR THE CHAOTIC INTERNET</p>
      <nav className="rl-footer-links" aria-label="Footer">
        {SECTIONS.map((s) => (
          <button key={s.id} type="button" onClick={() => scrollToSection(s.id, fx.motion)}>
            {s.label}
          </button>
        ))}
        <Link to="/login">Log in</Link>
      </nav>
      <ul className="rl-badges" aria-hidden>
        {BADGES.map((b, i) => (
          <li key={b} className={i % 2 ? "fx-loop" : undefined}>
            {b}
          </li>
        ))}
      </ul>
      <p className="rl-footer-ver">PBNify v{VERSION} · © the operators</p>
      <button type="button" className="rl-btn rl-top" onClick={() => scrollTo({ top: 0, behavior: fx.motion ? "smooth" : "auto" })}>
        ▲ BACK TO TOP
      </button>
    </footer>
  );
}
