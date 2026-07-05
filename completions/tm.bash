# tm bash completion - add to ~/.bashrc:  source <(tm --completion bash)
_tm_complete() {
    local cur="${COMP_WORDS[COMP_CWORD]}"
    local words="move send kill close attach new create rename split swap join break resize list next previous first last goto switch reload window pane session to from vertically horizontally"
    COMPREPLY=( $(compgen -W "$words" -- "$cur") )
}
complete -F _tm_complete tm
