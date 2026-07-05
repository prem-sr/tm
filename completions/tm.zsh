# tm zsh completion - add to ~/.zshrc:  source <(tm --completion zsh)
_tm() {
    local words
    words=(move send kill close attach new create rename split swap join break resize list next previous first last goto switch reload window pane session)
    compadd -a words
}
compdef _tm tm
