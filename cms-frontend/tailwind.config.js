/** @type {import('tailwindcss').Config} */
// The FoodPath palette (frontend/tailwind.config.js), so staff and visitors see one product.
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        bg: '#F5F6F2',
        surface: '#FFFFFF',
        ink: { DEFAULT: '#17201C', muted: '#4A5550' },
        border: { DEFAULT: '#DCE0DA', strong: '#C9CFC8' },
        primary: { DEFAULT: '#1E6A4C', soft: '#E4F0EA' },
        info: { DEFAULT: '#1F4E94', soft: '#EAF0FA' },
        warn: { DEFAULT: '#6E3410', soft: '#FBEBDD' },
        neutral: { soft: '#ECEEE9' },
      },
      borderRadius: { card: '16px', btn: '12px' },
      fontFamily: { sans: ['system-ui', '-apple-system', '"Segoe UI"', 'sans-serif'] },
      minHeight: { tap: '44px' },
    },
  },
  plugins: [],
};
