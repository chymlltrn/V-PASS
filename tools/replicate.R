# Reconstruct cohorts and risk sets from daily inputs, never use Python fitted quantities.
suppressPackageStartupMessages(library(survival))
options(digits=16)
read_panel <- function(file) {
  d <- read.csv(file, colClasses=c(pid="character"))
  d$date <- as.Date(d$date)
  d$age <- as.integer(d$date - as.Date(d$birth_date))
  d[order(d$pid,d$date),]
}
trial <- function(d) {
  d$t <- as.integer(d$date-min(d$date))
  prior <- function(x) c(0,head(cumsum(x),-1))
  keep <- ave(d$event+d$vaccinated,d$pid,FUN=prior)==0
  init <- glm(vaccinated ~ risk + age + t, family=binomial(), data=d[keep,],
              control=glm.control(epsilon=1e-12,maxit=100))
  stopifnot(init$converged)
  d$p <- predict(init,newdata=d,type="response")
  all <- list()
  for (start in seq(0,max(d$t)-13,7)) {
    base <- d[d$t==start & keep,]
    long <- d[d$t>=start & d$t<start+14 & d$pid %in% base$pid,]
    long$arm <- base$vaccinated[match(long$pid,base$pid)]
    long$k <- long$t-start
    stay <- ave(long$vaccinated,long$pid,FUN=cumsum)
    retain <- ave(long$event,long$pid,FUN=prior)==0 & (long$arm==1 | stay==0)
    long$w <- ave(ifelse(long$k==0 & long$arm==1,1/long$p,
                      ifelse(long$arm==1,1,1/(1-long$p))),long$pid,FUN=cumprod)
    all[[length(all)+1]] <- long[retain,]
  }
  z <- do.call(rbind,all)
  risks <- sapply(0:1,function(g) {
    f <- z[z$arm==g,]
    1-prod(1-tapply(f$event*f$w,f$k,sum)/tapply(f$w,f$k,sum))
  })
  c(control=risks[1],treated=risks[2],rr=risks[2]/risks[1])
}
series <- function(d) {
  d <- d[ave(d$event,d$pid,FUN=sum)>0,]
  shots <- d[d$vaccinated==1,]
  dt <- as.numeric(d$date-shots$date[match(d$pid,shots$pid)])
  d$w <- factor(ifelse(dt>=1 & dt<=7,1,ifelse(dt>=-14 & dt<0,2,
                ifelse(dt==0,3,ifelse(dt>=8 & dt<=21,4,0)))))
  d$month <- factor(format(d$date,"%m"))
  d$band <- factor(d$age %/% 90)
  # Identical at-risk time within a stratum gives the conditional Poisson likelihood.
  fit <- coxph(Surv(rep(1,nrow(d)),event) ~ w + month + band + strata(pid),
               data=d,ties="breslow",robust=FALSE,control=coxph.control(eps=1e-11))
  c(ri=unname(exp(coef(fit)[1])),sccs_se=sqrt(vcov(fit)[1,1]))
}
x <- read.csv("cox.csv")
f <- coxph(Surv(t,y) ~ z,data=x,weights=w,robust=TRUE,ties="breslow",control=coxph.control(eps=1e-10))
res <- c(trial(read_panel("sequential.csv")),series(read_panel("sccs.csv")),
         log_hr=unname(coef(f)[1]),cox_se=sqrt(vcov(f)[1,1]))
write.csv(data.frame(key=names(res),value=unname(res)),"results.csv",row.names=FALSE)
writeLines(c(R.version.string,as.character(packageVersion("survival"))),"versions.txt")
