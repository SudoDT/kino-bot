import { NavLink } from "react-router-dom";

const ITEMS = [
  { to: "/", label: "Asosiy", icon: "M3 10.5 12 3l9 7.5V21H3z" },
  { to: "/movies", label: "Kinolar", icon: "M4 4h16v16H4zM8 4v16M16 4v16M4 9h4M4 15h4M16 9h4M16 15h4" },
  { to: "/series", label: "Serial", icon: "M3 6h18v10H3zM8 20h8" },
  { to: "/search", label: "Qidiruv", icon: "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM20 20l-4.5-4.5" },
  { to: "/profile", label: "Profil", icon: "M12 4a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM4 21c0-4 4-6 8-6s8 2 8 6" },
];

export default function BottomNav() {
  return (
    <nav className="safe-bottom fixed inset-x-0 bottom-0 z-40 border-t border-white/[0.07] bg-ink-950/95 backdrop-blur-xl">
      <div className="mx-auto flex max-w-lg items-stretch justify-between px-1 py-1">
        {ITEMS.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.to === "/"}
            className={({ isActive }) =>
              `relative flex flex-1 flex-col items-center gap-1 rounded-lg py-1.5 text-[10px] font-medium transition ${
                isActive ? "text-brand-400" : "text-white/40 hover:text-white/70"
              }`
            }
          >
            {({ isActive }) => (
              <>
                {isActive && (
                  <span className="absolute -top-1 h-0.5 w-8 rounded-full bg-brand-500" />
                )}
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth={isActive ? 2.1 : 1.7}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  className="h-[21px] w-[21px]"
                >
                  <path d={item.icon} />
                </svg>
                {item.label}
              </>
            )}
          </NavLink>
        ))}
      </div>
    </nav>
  );
}

