%% 加载电压、容量实验数据和半电池数据到工作区
clear; clc; close all;
lfp_electrode_data=load('cathode.txt');
gr_electrode_data=load('anode.txt');
[charging_data] = readmatrix('25℃_0.1C.xlsx'); %xlsx版本
%[charging_data]=readmatrix('3-1-1.csv'); %csv版本
%%
I=65;  %根据实际放电电流大小更改  
Volt_FullCell=charging_data(:,2); %xlsx版本  
Cap_FullCell=charging_data(:,3); %xlsx版本
% Volt_FullCell=charging_data(:,2); %csv版本  
% Cap_FullCell=charging_data(:,3); %csv版本
Cap0=max(Cap_FullCell);      
Volt_Anode=gr_electrode_data(:,2);
Volt_Cathode=lfp_electrode_data(:,2);
x_Anode=gr_electrode_data(:,1);
y_Cathode=lfp_electrode_data(:,1);
figure (1); %看一下全电池电压容量图
plot(Cap_FullCell,Volt_FullCell) ;
xlabel('Capacity / Ah')
ylabel('Voltage / V')
set(gca,'fontname','arial','fontsize',12)

figure (2); %看一下半电池的OCV-SOC
plot(x_Anode,Volt_Anode) ;
hold on ; 
plot(y_Cathode,Volt_Cathode) ;
xlabel('electrode stoichiometry (x for anode, y for cathode)')
ylabel('Voltage / V')
set(gca,'fontname','arial','fontsize',12)
%% 遗传算法进行参数辨识
options=gaoptimset;
options.PopulationSize=8000;    %%% Size of population in GA
options.Generations=100;    %%% Number of population in GA
options.PlotFcns=@gaplotbestf;

% x_test = [0.05, 628, 0.95, 650, 0.001];  %先写一个定值看看能不能跑
% RMSE_test = FullCellVarCalcul(x_test, ...
%     y_Cathode, Volt_Cathode, ...
%     x_Anode,   Volt_Anode, ...
%     Volt_FullCell, Cap_FullCell, I)

for i=1:1
    [result,fval] = ga(@(x) FullCellVarCalcul(x, y_Cathode, Volt_Cathode, ...
    x_Anode, Volt_Anode, Volt_FullCell, Cap_FullCell, I), ...
    5, [], [], [], [], ...
    [0.8,  500, 0,  500, 0], ...   %min（y0  Cp  x0  Cn   R） 
    [1,  750, 0.2,  750, 5e-3], [], options);   %max（y0  Cp  x0  Cn   R）
result_1(:,i)=result';                                                                                                        
fval_1(:,i)=fval;
end
% 绘图显示拟合结果  

C_p=result_1(2);
C_n=result_1(4);

y_0=result_1(1);
x_0=result_1(3);
R=result_1(5);

%放电： y = y0 + Cap/Cp, x = x0 - Cap/Cn, +I*R
%充电： y = y0 - Cap/Cp, x = x0 + Cap/Cn, -I*R

y=y_0-Cap_FullCell/C_p;  %%注意充放电正负号 充电y越来越小 x越来越大
x=x_0+Cap_FullCell/C_n;
OCV_Cathode_Calcul=interp1(y_Cathode,Volt_Cathode,y,'linear','extrap');%插值获得正负极电势
OCV_Anode_Calcul=interp1(x_Anode,Volt_Anode,x,'linear','extrap');
Volt_Calcul=OCV_Cathode_Calcul-OCV_Anode_Calcul+I*R;  %%估计电池端电压，注意极化充放电正负号

figure('color','w')
plot(Cap_FullCell,OCV_Cathode_Calcul,'r','linewidth',1.5) %正极OCV-Q
hold on
plot(Cap_FullCell,Volt_FullCell,'linewidth',2.5)  %实测电池OCV-Q曲线
hold on
plot(Cap_FullCell,Volt_Calcul,'--','linewidth',1.5)  %模拟电池OCV-Q曲线
hold on
plot(Cap_FullCell,OCV_Anode_Calcul,'k','linewidth',1.5) %负极OCV-Q曲线
hold on
box off
HL=legend('Pos potential','FullCell potential','FullCell Calcul potential ','Neg potential','location','best');
xlabel('Capacity / Ah')
ylabel('Voltage / V')
set(gca,'fontname','arial','fontsize',11)
%%
Qnx100=C_n*x(end);
Q_Li=x_0*C_n+y_0*C_p;