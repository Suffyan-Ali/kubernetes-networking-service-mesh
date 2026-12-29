FROM scratch
COPY --chmod=0555 .lab/ferry /ferry
USER 10001:10001
ENTRYPOINT ["/ferry"]
