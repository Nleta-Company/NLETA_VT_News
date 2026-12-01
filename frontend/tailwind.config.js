/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      fontFamily: {
        sans: ['"DM Sans"', 'sans-serif'],
        display: ['"Manrope"', 'sans-serif'],
      },
      colors: {
        ink: '#152941',
        ocean: '#147d86',
        mist: '#eef5f4',
      },
      boxShadow: {
        card: '0 18px 50px rgba(21, 41, 65, .07)',
      },
    },
  },
  plugins: [],
}
