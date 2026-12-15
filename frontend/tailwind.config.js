/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  darkMode: 'class',
  theme: {
    extend: {
      colors: {
        obsidian: '#090d16',
        panel: '#111827',
        card: '#161f30',
        immich: {
          500: '#4250af',
          400: '#6366f1',
          300: '#818cf8',
        },
      },
    },
  },
  plugins: [],
};
