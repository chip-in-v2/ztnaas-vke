/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  theme: {
    extend: {
      colors: {
        ink: "#08111f",
        panel: "#101c2e",
        line: "#25324a",
        accent: "#38bdf8",
        mint: "#5eead4",
      },
      boxShadow: {
        glow: "0 0 40px rgba(56, 189, 248, 0.12)",
      },
    },
  },
  plugins: [],
};
