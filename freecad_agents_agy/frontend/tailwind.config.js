/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        workbench: {
          bg: '#0b0f17',
          panel: '#111827',
          border: '#1f2937',
          accent: '#38bdf8',
        },
      },
    },
  },
  plugins: [],
};
