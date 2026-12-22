import { createContext, useContext } from 'react'

export const ExactAmounts = createContext(false)

export const useExactAmounts = () => useContext(ExactAmounts)
