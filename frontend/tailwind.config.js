/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  theme: {
    extend: {
      colors: {
        // Deep cinema base — asilmedia-style near-black with a blue cast
        ink: {
          950: "#06070c",
          900: "#0a0c14",
          850: "#0f121c",
          800: "#141824",
          750: "#1a1f2e",
          700: "#232939",
          600: "#323a4e",
        },
        // Primary accent (amber/gold) — used for CTAs and active states
        brand: {
          50: "#fff9ed",
          100: "#fff0d4",
          300: "#ffd08a",
          400: "#ffbe5c",
          500: "#ffa726",
          600: "#f79b11",
          700: "#d97c06",
        },
        // Secondary accent (teal) — "new"/"free" badges
        accent: {
          400: "#3ddc97",
          500: "#22c98a",
          600: "#12a870",
        },
        gold: "#ffc857",
      },
      fontFamily: {
        sans: ["Inter", "system-ui", "-apple-system", "Segoe UI", "sans-serif"],
        display: ["Manrope", "Inter", "system-ui", "sans-serif"],
      },
      boxShadow: {
        glow: "0 0 40px -12px rgba(255, 167, 38, 0.55)",
        card: "0 18px 50px -24px rgba(0, 0, 0, 0.95)",
        header: "0 8px 32px -12px rgba(0, 0, 0, 0.85)",
      },
      animation: {
        "fade-in": "fadeIn 0.35s ease-out both",
        "slide-up": "slideUp 0.4s ease-out both",
        shimmer: "shimmer 1.6s linear infinite",
      },
      keyframes: {
        fadeIn: { "0%": { opacity: "0" }, "100%": { opacity: "1" } },
        slideUp: {
          "0%": { opacity: "0", transform: "translateY(14px)" },
          "100%": { opacity: "1", transform: "translateY(0)" },
        },
        shimmer: {
          "0%": { backgroundPosition: "-500px 0" },
          "100%": { backgroundPosition: "500px 0" },
        },
      },
      backgroundImage: {
        "hero-fade":
          "linear-gradient(to top, #06070c 2%, rgba(6,7,12,0.92) 30%, rgba(6,7,12,0.45) 65%, transparent)",
        "hero-side":
          "linear-gradient(to right, #06070c 0%, rgba(6,7,12,0.9) 35%, rgba(6,7,12,0.3) 70%, transparent)",
      },
      gridTemplateColumns: {
        posters: "repeat(auto-fill, minmax(150px, 1fr))",
      },
    },
  },
  plugins: [],
};

